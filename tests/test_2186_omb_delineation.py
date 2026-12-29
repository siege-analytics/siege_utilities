"""OMB principal-city delineation provider (#2186).

Offline tests: the provider reads a cached real-derived fixture (a 5-row slice
of the real Census ``list2_2023.xlsx`` principal-cities workbook — real public
FIPS/CBSA values, most rows dropped) so no network is touched. The stdlib
OOXML reader is also exercised against the real full file structure by the
fixture being produced from it.
"""

import shutil
from pathlib import Path

import pytest

from siege_utilities.geo.providers.omb_delineation import (
    OMBDelineationError,
    OMBDelineationProvider,
    _col_index,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "omb_2186"


@pytest.fixture
def provider(tmp_path):
    # Copy the cached fixture into an isolated per-test cache_dir so the
    # provider's download/atomic-write path (a cache hit, no network) can never
    # mutate the committed fixture in place. Pointing cache_dir straight at
    # FIXTURE_DIR let a write-path change corrupt list2_2023.xlsx and
    # cross-contaminate other tests/mutants (#2671 audit finding).
    cache = tmp_path / "omb_cache"
    shutil.copytree(FIXTURE_DIR, cache)
    return OMBDelineationProvider(cache_dir=str(cache))


def test_principal_cities_parse_real_rows(provider):
    recs = provider.principal_cities(2023)
    # Five real principal-city rows; the trailing no-FIPS footnote is skipped.
    assert len(recs) == 5
    by_geoid = {r["geoid"]: r for r in recs}
    assert by_geoid["0644000"]["city_name"] == "Los Angeles"
    assert by_geoid["0644000"]["cbsa_code"] == "31080"
    assert by_geoid["3651000"]["city_name"] == "New York"
    # Every GEOID is a clean 7-digit state+place FIPS.
    assert all(len(g) == 7 and g.isdigit() for g in by_geoid)


def test_principal_city_geoids_is_membership_set(provider):
    geoids = provider.principal_city_geoids(2023)
    assert isinstance(geoids, frozenset)
    assert "0644000" in geoids            # Los Angeles — principal city
    assert "1714000" in geoids            # Chicago — principal city
    assert "9999999" not in geoids


def test_unsupported_vintage_raises(provider):
    # 2020 is published only as legacy .xls and is intentionally unsupported.
    with pytest.raises(OMBDelineationError) as exc:
        provider.principal_cities(2020)
    assert "2020" in str(exc.value)
    assert "2023" in str(exc.value)       # names the supported vintage


def test_footnote_row_without_fips_is_skipped(provider):
    # The fixture's trailing note row carries no FIPS and must not appear.
    geoids = provider.principal_city_geoids(2023)
    assert len(geoids) == 5


@pytest.mark.parametrize(
    "ref,expected",
    [("A4", 0), ("B1", 1), ("F10", 5), ("Z2", 25), ("AA1", 26), ("AB3", 27)],
)
def test_col_index(ref, expected):
    assert _col_index(ref) == expected


# ---------------------------------------------------------------------------
# Mutation-hardening (#2671, omb cert correction): kill the correctness-critical
# survivors revealed by the clean-tree re-verify in _parse_principal_cities.
# openpyxl (dev/test-only) builds edge-case workbooks; the source reader stays
# stdlib OOXML.
# ---------------------------------------------------------------------------


def _write_omb_workbook(path, data_rows):
    """Minimal OMB principal-cities .xlsx: the required header row + data rows."""
    openpyxl = __import__("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["FIPS State Code", "FIPS Place Code", "CBSA Code",
               "CBSA Title", "Principal City Name"])
    for r in data_rows:
        ws.append(r)
    wb.save(path)


def test_nondigit_row_does_not_truncate_remaining_cities(tmp_path):
    """A non-numeric/footnote row in the MIDDLE of the sheet must be SKIPPED
    (continue), not stop parsing (break) — otherwise every principal city after
    it is silently dropped (truncated list = wrong result). Kills the
    continue->break mutant."""
    import pytest
    pytest.importorskip("openpyxl")
    cache = tmp_path / "c"
    cache.mkdir()
    _write_omb_workbook(cache / "list2_2023.xlsx", [
        ["06", "44000", "31080", "Los Angeles-Long Beach-Anaheim", "Los Angeles"],
        ["NOTE", "see footnote", "", "", ""],          # non-digit row in the MIDDLE
        ["36", "51000", "35620", "New York-Newark-Jersey City", "New York"],
    ])
    recs = OMBDelineationProvider(cache_dir=str(cache)).principal_cities(2023)
    geoids = {r["geoid"] for r in recs}
    assert "0644000" in geoids
    assert "3651000" in geoids, "city after a non-digit row was truncated (continue->break)"


def test_short_state_and_place_fips_are_zero_padded(tmp_path):
    """State/place FIPS that lost leading zeros ('6'/'4400') must be
    zfill(2)/zfill(5) -> '06'/'04400' so the GEOID is a clean 7-digit
    state+place code. Kills the zfill(2) AND zfill(5) NumberReplacers (a wrong
    width yields a malformed GEOID = wrong census geography)."""
    import pytest
    pytest.importorskip("openpyxl")
    cache = tmp_path / "c2"
    cache.mkdir()
    _write_omb_workbook(cache / "list2_2023.xlsx", [
        ["6", "4400", "31080", "Los Angeles-Long Beach-Anaheim", "Los Angeles"],
    ])
    recs = OMBDelineationProvider(cache_dir=str(cache)).principal_cities(2023)
    assert recs[0]["geoid"] == "0604400"
    assert len(recs[0]["geoid"]) == 7
