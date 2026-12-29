"""Tests for composite batch geocoder (SU#626)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from siege_utilities.geo.providers.batch_geocoder import (
    AddressInput,
    BatchGeocoder,
    BatchGeocodingResult,
    GeocodingResult,
    MatchQuality,
)
from siege_utilities.geo.providers.composite_geocoder import (
    CompositeBatchGeocoder,
    _quality_rank,
)


# ---------------------------------------------------------------------------
# Stub backends for testing
# ---------------------------------------------------------------------------


class _StubGeocoder(BatchGeocoder):
    """Configurable stub backend for testing."""

    def __init__(self, name, results=None, available=True, raises=None,
                 reverse=False, omit=None):
        self._name = name
        self._results = results or {}
        self._available = available
        self._raises = raises
        # reverse: return the per-address results in reversed order; omit: a
        # set of address keys the backend drops entirely (so it returns fewer
        # results than inputs). Both exercise the id-vs-position matching in
        # the composite (#1410): a correct composite keys off input_id, so a
        # reordered or short result list must not misassign a result to the
        # wrong address.
        self._reverse = reverse
        self._omit = set(omit or ())
        self.called_with = None

    @property
    def backend_name(self):
        return self._name

    def is_available(self):
        return self._available

    def geocode(self, addresses, **kwargs):
        if self._raises:
            raise self._raises
        self.called_with = addresses
        result = BatchGeocodingResult(backend=self._name)
        built = []
        for addr in addresses:
            key = addr.street if isinstance(addr, AddressInput) else str(addr)
            if key in self._omit:
                continue  # backend drops this input entirely (short result)
            if key in self._results:
                built.append(replace(
                    self._results[key], input_id=addr.input_id, input_address=addr.one_line,
                ))
            else:
                built.append(GeocodingResult(
                    input_address=addr.one_line if isinstance(addr, AddressInput) else str(addr),
                    input_id=addr.input_id,
                    match_quality=MatchQuality.NO_MATCH.value,
                    backend=self._name,
                ))
        if self._reverse:
            built.reverse()
        result.results.extend(built)
        return result


def _gr(input_id, quality, backend, lat=41.0, lon=-87.0, **kw):
    return GeocodingResult(
        input_address=f"addr-{input_id}",
        input_id=input_id,
        lat=lat,
        lon=lon,
        match_quality=quality,
        backend=backend,
        **kw,
    )


# ---------------------------------------------------------------------------
# Quality rank tests
# ---------------------------------------------------------------------------


class TestQualityRank:
    def test_ordering(self):
        assert _quality_rank(MatchQuality.EXACT.value) > _quality_rank(MatchQuality.INTERPOLATED.value)
        assert _quality_rank(MatchQuality.INTERPOLATED.value) > _quality_rank(MatchQuality.APPROXIMATE.value)
        assert _quality_rank(MatchQuality.APPROXIMATE.value) > _quality_rank(MatchQuality.CENTROID.value)
        assert _quality_rank(MatchQuality.CENTROID.value) > _quality_rank(MatchQuality.NO_MATCH.value)

    def test_unknown_quality(self):
        assert _quality_rank("unknown") == 0


# ---------------------------------------------------------------------------
# Configuration tests
# ---------------------------------------------------------------------------


class TestCompositeConfig:
    def test_backend_name(self):
        g = CompositeBatchGeocoder(backends=[_StubGeocoder("a")])
        assert g.backend_name == "composite"

    def test_requires_at_least_one_backend(self):
        with pytest.raises(ValueError, match="At least one backend"):
            CompositeBatchGeocoder(backends=[])

    def test_empty_input(self):
        g = CompositeBatchGeocoder(backends=[_StubGeocoder("a")])
        result = g.geocode([])
        assert result.total == 0

    def test_all_unavailable_returns_error(self):
        g = CompositeBatchGeocoder(backends=[
            _StubGeocoder("a", available=False),
            _StubGeocoder("b", available=False),
        ])
        result = g.geocode(["123 Main St"])
        assert len(result.errors) == 2
        assert "No available" in result.errors[0]
        assert "input_id '0'" in result.errors[1]
        assert "123 Main St" not in result.errors[1]


# ---------------------------------------------------------------------------
# Fallback behavior tests
# ---------------------------------------------------------------------------


class TestCompositeFallback:
    def test_first_backend_succeeds(self):
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "census"),
        })
        b2 = _StubGeocoder("nominatim")
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.total == 1
        assert result.results[0].backend == "census"
        assert result.results[0].match_quality == MatchQuality.EXACT.value
        assert b2.called_with is None

    def test_fallback_to_second_backend(self):
        b1 = _StubGeocoder("census", results={})
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.total == 1
        assert result.results[0].backend == "nominatim"
        assert result.results[0].matched

    def test_keeps_best_result_across_backends(self):
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.CENTROID.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(
            backends=[b1, b2],
            min_quality=MatchQuality.INTERPOLATED.value,
        )
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "nominatim"
        assert result.results[0].match_quality == MatchQuality.APPROXIMATE.value

    def test_mixed_results_partial_fallback(self):
        b1 = _StubGeocoder("census", results={
            "addr1": _gr("0", MatchQuality.EXACT.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "addr2": _gr("1", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["addr1", "addr2"])

        assert result.total == 2
        assert result.results[0].backend == "census"
        assert result.results[1].backend == "nominatim"

    def test_results_matched_by_id_not_position_when_reordered(self):
        """#1410: a backend that returns results in a different order than the
        inputs must not cause the composite to misassign them. Each input must
        get its OWN result (by input_id), not the one at its position."""
        b = _StubGeocoder(
            "census",
            results={
                "addr0": _gr("x", MatchQuality.EXACT.value, "census", lat=10.0),
                "addr1": _gr("x", MatchQuality.EXACT.value, "census", lat=11.0),
                "addr2": _gr("x", MatchQuality.EXACT.value, "census", lat=12.0),
            },
            reverse=True,  # backend emits addr2, addr1, addr0
        )
        g = CompositeBatchGeocoder(backends=[b])
        result = g.geocode(["addr0", "addr1", "addr2"])

        by_id = {r.input_id: r for r in result.results}
        # addr0 is input_id "0" and must carry lat 10.0, not 12.0 (position 0
        # of the reversed list). A positional zip would swap these.
        assert by_id["0"].lat == pytest.approx(10.0)
        assert by_id["1"].lat == pytest.approx(11.0)
        assert by_id["2"].lat == pytest.approx(12.0)

    def test_short_result_list_does_not_shift_assignments(self):
        """#1410: a backend that returns FEWER results than inputs (dropping a
        middle address) must leave the other inputs correctly matched and the
        dropped one unmatched — not shift every later result up by one."""
        b1 = _StubGeocoder(
            "census",
            results={
                "addr0": _gr("x", MatchQuality.EXACT.value, "census", lat=10.0),
                "addr1": _gr("x", MatchQuality.EXACT.value, "census", lat=11.0),
                "addr2": _gr("x", MatchQuality.EXACT.value, "census", lat=12.0),
            },
            omit={"addr1"},  # backend silently drops addr1
        )
        g = CompositeBatchGeocoder(backends=[b1])
        result = g.geocode(["addr0", "addr1", "addr2"])

        by_id = {r.input_id: r for r in result.results}
        assert by_id["0"].lat == pytest.approx(10.0)
        assert by_id["2"].lat == pytest.approx(12.0)  # NOT shifted onto id 1
        # The dropped address gets no match, not addr2's result.
        assert not by_id["1"].matched

    def test_backend_exception_continues_to_next(self):
        b1 = _StubGeocoder("census", raises=RuntimeError("API down"))
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.total == 1
        assert result.results[0].backend == "nominatim"

    def test_skip_unavailable_backends(self):
        b1 = _StubGeocoder("tamu", available=False)
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "nominatim"
        assert b1.called_with is None

    def test_dont_skip_unavailable_when_disabled(self):
        b1 = _StubGeocoder("tamu", available=False, results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "tamu"),
        })
        g = CompositeBatchGeocoder(backends=[b1], skip_unavailable=False)
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "tamu"

    def test_all_backends_fail_returns_no_match(self):
        b1 = _StubGeocoder("census", results={})
        b2 = _StubGeocoder("nominatim", results={})
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.total == 1
        assert not result.results[0].matched

    def test_quality_threshold_triggers_fallback(self):
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.CENTROID.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.INTERPOLATED.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(
            backends=[b1, b2],
            min_quality=MatchQuality.APPROXIMATE.value,
        )
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "nominatim"

    def test_exact_threshold_only_accepts_exact(self):
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.INTERPOLATED.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(
            backends=[b1, b2],
            min_quality=MatchQuality.EXACT.value,
        )
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "nominatim"

    def test_three_backends_chain(self):
        b1 = _StubGeocoder("census", results={})
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.CENTROID.value, "nominatim"),
        })
        b3 = _StubGeocoder("tamu", results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "tamu"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2, b3])
        result = g.geocode(["123 Main St"])

        assert result.results[0].backend == "tamu"

    def test_preserves_input_ids(self):
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("MY-ID", MatchQuality.EXACT.value, "census"),
        })
        g = CompositeBatchGeocoder(backends=[b1])
        result = g.geocode([
            {"street": "123 Main St", "city": "Chicago", "state": "IL", "id": "MY-ID"},
        ])

        assert result.results[0].input_id == "MY-ID"

    def test_stops_early_when_all_resolved(self):
        b1 = _StubGeocoder("census", results={
            "a": _gr("0", MatchQuality.EXACT.value, "census"),
            "b": _gr("1", MatchQuality.EXACT.value, "census"),
        })
        b2 = _StubGeocoder("nominatim")
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["a", "b"])

        assert result.matched_count == 2
        assert b2.called_with is None

    def test_multiple_addresses_different_backends(self):
        b1 = _StubGeocoder("census", results={
            "a": _gr("0", MatchQuality.EXACT.value, "census"),
            "c": _gr("2", MatchQuality.EXACT.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "b": _gr("1", MatchQuality.APPROXIMATE.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["a", "b", "c"])

        assert result.total == 3
        assert result.results[0].backend == "census"
        assert result.results[1].backend == "nominatim"
        assert result.results[2].backend == "census"


# ---------------------------------------------------------------------------
# Mutation-hardening tests (#2671): pin behaviour the pre-existing suite
# executed but did not assert on (surfaced by cosmic-ray survivors).
# ---------------------------------------------------------------------------


class TestCompositeAcceptanceBoundary:
    def test_result_exactly_at_min_quality_is_accepted_without_fallback(self):
        """A result whose quality EQUALS min_quality must be accepted (>=,
        not >), so no later backend is consulted. The pre-existing
        test_stops_early used EXACT (strictly above the default APPROXIMATE
        min), so it could not catch a `>=`->`>` boundary regression."""
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(
            backends=[b1, b2], min_quality=MatchQuality.APPROXIMATE.value,
        )
        result = g.geocode(["123 Main St"])

        # Accepted at the boundary -> kept census's approximate, never fell back.
        assert result.results[0].match_quality == MatchQuality.APPROXIMATE.value
        assert result.results[0].backend == "census"
        assert b2.called_with is None

    def test_approximate_result_resolves_and_is_not_mistaken_for_error(self):
        """The accept gate is `quality != ERROR and rank >= min`. A plain
        approximate result must satisfy the first clause (value-inequality to
        "error"), resolving the row so no fallback happens."""
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.APPROXIMATE.value, "census"),
        })
        b2 = _StubGeocoder("nominatim")
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.results[0].match_quality == MatchQuality.APPROXIMATE.value
        assert b2.called_with is None


class TestCompositeErrorQualityHandling:
    def test_error_quality_as_plain_string_falls_back_and_is_surfaced(self):
        """A backend may set match_quality from a parsed response as a plain
        string rather than the interned MatchQuality.ERROR.value object. The
        composite must recognise it by VALUE (==, not `is`): fall back to a
        matching backend AND surface the error because a non-error result was
        kept."""
        err = "zerror"[1:]  # == "error" but a distinct, non-interned object
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", err, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", MatchQuality.EXACT.value, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.results[0].match_quality == MatchQuality.EXACT.value
        assert result.results[0].backend == "nominatim"
        assert any("error result" in e.lower() and "census" in e.lower()
                   for e in result.errors)

    def test_error_is_kept_over_a_prior_unmatched_no_match(self):
        """When the only prior result is unmatched (NO_MATCH) and a later
        backend returns an ERROR, the ERROR is kept as the row's result (the
        `not prev.matched and quality == ERROR` clause). Uses a non-interned
        "error" string so the clause is pinned by value, not identity."""
        err = "zerror"[1:]
        b1 = _StubGeocoder("census", results={
            "123 Main St": _gr("0", MatchQuality.NO_MATCH.value, "census"),
        })
        b2 = _StubGeocoder("nominatim", results={
            "123 Main St": _gr("0", err, "nominatim"),
        })
        g = CompositeBatchGeocoder(backends=[b1, b2])
        result = g.geocode(["123 Main St"])

        assert result.results[0].match_quality == MatchQuality.ERROR.value
