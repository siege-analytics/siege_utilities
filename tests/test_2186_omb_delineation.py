"""OMB principal-city delineation provider (#2186).

Offline tests: the provider reads a cached real-derived fixture (a 5-row slice
of the real Census ``list2_2023.xlsx`` principal-cities workbook — real public
FIPS/CBSA values, most rows dropped) so no network is touched. The stdlib
OOXML reader is also exercised against the real full file structure by the
fixture being produced from it.
"""

from pathlib import Path

import pytest

from siege_utilities.geo.providers.omb_delineation import (
    OMBDelineationError,
    OMBDelineationProvider,
    _col_index,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "omb_2186"


@pytest.fixture
def provider():
    # cache_dir holds list2_2023.xlsx, so _download is a cache hit (no network).
    return OMBDelineationProvider(cache_dir=str(FIXTURE_DIR))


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
