"""Mutation-kill coverage for the census-TIGER URL / year-vintage / FIPS
construction in ``siege_utilities.geo.spatial_data`` (#2674 A3/A4 core).

These classifiers decide the EXACT download URL for a (year, boundary_type,
state_fips): a wrong year-vintage abbreviation (tabblock10 vs tabblock20 vs
tabblock; zcta510 vs zcta520; uac10 vs uac20), a wrong FIPS guard (ANRC is
Alaska-only, FIPS '02'), or a wrong VTD-PL vintage silently downloads the WRONG
geography. The baseline suite exercised these branches but did not pin the
resulting string, so comparison/number mutants on the year boundaries survived.
Each test pins the EXACT URL (or the raise) at the mutated boundary; the clean
values are cross-checked against the published Census TIGER paths. No network
(directory listings stubbed) and no DB.
"""
from unittest.mock import patch

import pytest

from siege_utilities.geo import spatial_data as sd
from siege_utilities.geo.boundary_result import BoundaryConfigurationError

T = "https://www2.census.gov/geo/tiger"

# Stubbed TIGER directory listings per year (no network).
_LISTING = {
    2010: "ANRC BG CD COUNTY STATE TABBLOCK TRACT UAC ZCTA5",
    2012: "ANRC BG CD COUNTY STATE TABBLOCK TRACT UAC ZCTA5 SUBMCD",
    2019: "ANRC BG CD COUNTY STATE TABBLOCK TRACT UAC ZCTA5 SUBMCD",
    2020: "BG CD COUNTY STATE TABBLOCK20 TRACT UAC20 ZCTA520",
    2021: "BG CD COUNTY STATE TABBLOCK20 TRACT UAC ZCTA520",
}


@pytest.fixture
def discovery():
    D = sd.CensusDirectoryDiscovery
    with patch.object(D, "get_year_directory_contents",
                      lambda self, year, *a, **k: _LISTING[year].split()), \
         patch.object(D, "get_available_years",
                      lambda self, *a, **k: sorted(_LISTING)):
        yield D(timeout=1)


# (year, boundary_type, state_fips, exact_url) — pins the year-vintage abbrev
# and FIPS path that the surviving mutants flip.
URL_CASES = [
    # TABBLOCK vintage: year>=2020 -> tabblock20; 2011<=year<=2013 -> tabblock;
    # else -> tabblock10. Kills the `>= 2020` and `2011 <= year <= 2013` mutants.
    (2019, "block", "01", f"{T}/TIGER2019/TABBLOCK/tl_2019_01_tabblock10.zip"),
    (2020, "block", "01", f"{T}/TIGER2020/TABBLOCK20/tl_2020_01_tabblock20.zip"),
    (2012, "block", "01", f"{T}/TIGER2012/TABBLOCK/tl_2012_01_tabblock.zip"),
    # ZCTA vintage: year>=2020 -> zcta520 (+ ZCTA520 dir); else zcta510 (+ ZCTA5).
    (2019, "zcta", None, f"{T}/TIGER2019/ZCTA5/tl_2019_us_zcta510.zip"),
    (2020, "zcta", None, f"{T}/TIGER2020/ZCTA520/tl_2020_us_zcta520.zip"),
    # UAC: uac10 pre-2020, and the year==2021 exception also stays uac10.
    (2019, "uac", None, f"{T}/TIGER2019/UAC/tl_2019_us_uac10.zip"),
    (2021, "uac", None, f"{T}/TIGER2021/UAC/tl_2021_us_uac10.zip"),
    # SUBMCD: year>=2013 -> subbarrio; else submcd. Kills the `>= 2013` mutant.
    (2019, "submcd", "02", f"{T}/TIGER2019/SUBMCD/tl_2019_02_subbarrio.zip"),
    (2012, "submcd", "02", f"{T}/TIGER2012/SUBMCD/tl_2012_02_submcd.zip"),
    # ANRC is Alaska-only; a national request defaults to FIPS '02'.
    (2019, "anrc", None, f"{T}/TIGER2019/ANRC/tl_2019_02_anrc.zip"),
    (2019, "anrc", "02", f"{T}/TIGER2019/ANRC/tl_2019_02_anrc.zip"),
]


@pytest.mark.parametrize("year,layer,state,url", URL_CASES, ids=lambda v: str(v))
def test_construct_download_url_exact_vintage(discovery, year, layer, state, url):
    assert discovery.construct_download_url(year, layer, state) == url


def test_anrc_rejects_non_alaska_fips(discovery):
    """ANRC with a non-'02' state FIPS must raise (kills `state_fips != '02'`)."""
    with pytest.raises(BoundaryConfigurationError):
        discovery.construct_download_url(2019, "anrc", "06")


# --- _construct_vtd_pl_url: 2020 PL has a distinct path; 2010 is unsupported --
def test_vtd_pl_url_2020_exact():
    assert sd.CensusDirectoryDiscovery._construct_vtd_pl_url(2020, "01") == (
        f"{T}/TIGER2020PL/STATE/01_ALABAMA/01/tl_2020_01_vtd20.zip"
    )


def test_vtd_pl_url_2010_unsupported_raises():
    from siege_utilities.geo.boundary_result import BoundaryDiscoveryError
    with pytest.raises(BoundaryDiscoveryError):
        sd.CensusDirectoryDiscovery._construct_vtd_pl_url(2010, "01")


# --- _parse_year_links: HTML dir listing -> available years (pure) -----------

def _links_html(*hrefs):
    return ("<html><body>"
            + "".join(f'<a href="{h}">{h}</a>' for h in hrefs)
            + "</body></html>").encode()


def test_parse_year_links_extracts_tiger_and_genz_years():
    disc = sd.CensusDirectoryDiscovery(timeout=1)
    years = disc._parse_year_links(_links_html("TIGER2019/", "TIGER2020/", "GENZ2015/"))
    assert years == [2015, 2019, 2020]


def test_parse_year_links_tgrgdb_pkg_add_2000_century():
    """TGRGDB13 / TGRGPKG24 encode a 2-digit year => 2000 + NN (kills the
    `2000 +` offset and the `'TGRGDB' in href or 'TGRGPKG' in href` branch)."""
    disc = sd.CensusDirectoryDiscovery(timeout=1)
    assert disc._parse_year_links(_links_html("TGRGDB13/")) == [2013]
    assert disc._parse_year_links(_links_html("TGRGPKG24/")) == [2024]


def test_parse_year_links_dedupes_and_sorts():
    disc = sd.CensusDirectoryDiscovery(timeout=1)
    assert disc._parse_year_links(
        _links_html("TIGER2020/", "TIGER2019/", "TIGER2020/")) == [2019, 2020]


def test_parse_year_links_rejects_out_of_range_years():
    """`1990 <= year <= now+1` bound: a sub-1990 or absurd-future dir is dropped."""
    disc = sd.CensusDirectoryDiscovery(timeout=1)
    out = disc._parse_year_links(_links_html("TIGER1980/", "TIGER2019/", "TIGER3000/"))
    assert out == [2019]
