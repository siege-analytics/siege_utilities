"""Property tests for geocoding — SU-1 invariants.

These tests verify that geocoding functions handle arbitrary inputs
without crashing and that outputs satisfy domain invariants.

They assert an *input-robustness* invariant of the functions themselves, not a
live integration with public Nominatim. Left unmocked they drive the real
public-OSM path: ``use_nominatim_geocoder`` sleeps a rate-limit floor before
every attempt, makes a 10s-timeout network call, and backs off ``2**attempt``
on a transient error. One arbitrary query can therefore take ~30s, and with
``max_examples`` and ``deadline=None`` a single property test could run until it
exhausted the battle-test job's 1800s budget — one stuck test hiding every
later result (#1956).

The ``_offline_geocoder`` autouse fixture keeps these tests deterministic and
fast: it stubs the Nominatim client to a benign no-match (never raising, so the
source's error-mapping branch — owned separately — is untouched) and no-ops the
rate-limit/backoff sleeps. Each property test additionally carries a finite
Hypothesis ``deadline`` and a ``pytest.mark.timeout`` backstop, so any residual
slow or stuck example fails *that test by name* instead of the whole job.
"""

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings, HealthCheck
import hypothesis.strategies as st


# Valid WGS84 coordinate ranges
latitudes = st.floats(min_value=-90, max_value=90, allow_nan=False, allow_infinity=False)
longitudes = st.floats(min_value=-180, max_value=180, allow_nan=False, allow_infinity=False)

# Per-example Hypothesis deadline and per-test wall-clock backstop. With the
# offline stub every example is sub-millisecond, so these never trip in a
# healthy run; they exist purely to bound a regression (a reintroduced live
# call or sleep) to a single named failure rather than a job-eating hang.
_EXAMPLE_DEADLINE_MS = 2000
_TEST_TIMEOUT_S = 30


@pytest.fixture(autouse=True)
def _offline_geocoder(monkeypatch):
    """Keep the geocoder property tests offline and fast (#1956).

    Stubs the module's ``Nominatim`` so ``geocode()`` returns ``None`` (a benign
    no-match) immediately — no network, and it never raises, so the geocoder's
    error-handling branch is not exercised here. Also replaces the module's own
    ``time`` binding with a no-op ``sleep`` so the rate-limit and retry-backoff
    delays vanish.
    """
    import types

    from siege_utilities.geo import geocoding

    class _OfflineNominatim:
        def __init__(self, *args, **kwargs):
            pass

        def geocode(self, *args, **kwargs):
            return None

    monkeypatch.setattr(geocoding, "Nominatim", _OfflineNominatim)
    # Patch geocoding's OWN ``time`` binding, not the shared ``time.sleep``
    # (patching the process-wide ``time.sleep`` would stop other threads from
    # waiting — #1917). geocoding uses only ``time.sleep``, so a namespace with
    # a no-op ``sleep`` fully covers it.
    monkeypatch.setattr(
        geocoding, "time",
        types.SimpleNamespace(sleep=lambda *args, **kwargs: None),
    )


def _assert_valid_coordinate(result):
    """Any non-None get_coordinates result is a (lat, lon) pair inside the
    WGS84 domain (#2538). None (no match / offline) trivially passes, so this
    stays a crash-fuzz test offline but pins the domain invariant whenever the
    geocoder returns a point."""
    if result is None:
        return
    lat, lon = result
    assert -90.0 <= lat <= 90.0, lat
    assert -180.0 <= lon <= 180.0, lon


class TestGetCoordinatesProperties:
    """Property tests for get_coordinates."""

    @pytest.mark.timeout(_TEST_TIMEOUT_S)
    @given(st.text(max_size=200))
    @settings(
        suppress_health_check=[HealthCheck.too_slow],
        max_examples=50,
        deadline=_EXAMPLE_DEADLINE_MS,
    )
    def test_never_crashes_on_arbitrary_input(self, address):
        """get_coordinates must not raise unexpected exceptions on any string."""
        from siege_utilities.geo.geocoding import get_coordinates, GeocodingError

        try:
            result = get_coordinates(address)
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        _assert_valid_coordinate(result)

    @pytest.mark.timeout(_TEST_TIMEOUT_S)
    @given(latitudes, longitudes)
    @settings(max_examples=30, deadline=_EXAMPLE_DEADLINE_MS)
    def test_coordinate_string_does_not_crash(self, lat, lon):
        """Coordinate-like strings should not crash, and any returned point is
        a valid WGS84 coordinate (#2538)."""
        from siege_utilities.geo.geocoding import get_coordinates, GeocodingError

        try:
            result = get_coordinates(f"{lat}, {lon}")
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        _assert_valid_coordinate(result)


class TestNominatimGeocoderProperties:
    """Property tests for use_nominatim_geocoder."""

    @pytest.mark.timeout(_TEST_TIMEOUT_S)
    @given(st.text(min_size=1, max_size=100))
    @settings(
        suppress_health_check=[HealthCheck.too_slow],
        max_examples=30,
        deadline=_EXAMPLE_DEADLINE_MS,
    )
    def test_never_crashes_on_arbitrary_query(self, query):
        """use_nominatim_geocoder must not raise unexpected exceptions."""
        from siege_utilities.geo.geocoding import use_nominatim_geocoder, GeocodingError

        try:
            result = use_nominatim_geocoder(query)
        except (ValueError, TypeError, KeyError, AttributeError, GeocodingError):
            # GeocodingError is the documented typed failure (network/service
            # error, e.g. a 400 on a malformed query) -- graceful, not a crash.
            result = None
        # Any non-None return must be a valid JSON document (#2538), not an
        # arbitrary string — the function's documented contract.
        if result is not None:
            import json
            assert isinstance(json.loads(result), (dict, list))
