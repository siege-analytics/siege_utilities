"""PL 94-171 geo-header fields use the verified Census names (#1944).

CHAESSION/AIESSION/AESSION did not appear in the Census 2020 P.L. 94-171 field
list. Verified against the 2020 Census State Redistricting Data (P.L. 94-171)
Summary File States Technical Documentation, Ch. 2 "Geographic Header Record,
Figure 2-4", they are renamed to CHARITER / AIANHH / AIHHTLI. For one release
the old names are still emitted as deprecated alias columns.
"""

from io import BytesIO
import warnings
import zipfile

import pandas as pd
import pytest

from siege_utilities.geo.census_files import pl_downloader

_MISSPELLED = ("CHAESSION", "AIESSION", "AESSION")
_CORRECTED = ("CHARITER", "AIANHH", "AIHHTLI")


# --- static spec assertions (no network) -----------------------------------

def test_specs_use_verified_names_not_misspellings():
    for bad in _MISSPELLED:
        assert bad not in pl_downloader.GEO_COLUMNS_2020
        assert bad not in pl_downloader._PL_LINKING_COLUMNS
    assert "CHARITER" in pl_downloader._PL_LINKING_COLUMNS
    assert set(_CORRECTED) <= set(pl_downloader.GEO_COLUMNS_2020)
    # Rename changes parsed-cache column names, so the schema version advanced.
    assert pl_downloader._PL_CACHE_SCHEMA_VERSION >= 4


# --- offline end-to-end via a synthetic archive ----------------------------

def _geo_record():
    fields = [""] * 37
    fields[:15] = [
        "PLST", "CA", "140", "00", "00", "000", "00", "0000001",
        "1400000US06037101110", "06037101110", "4", "9", "06",
        "01779778", "037",
    ]
    fields[32:35] = ["101110", "1", "1001"]
    return "|".join(fields) + "\n"


def _segment_record(segment, *tables):
    fields = ["PLST", "CA", "000", f"{segment:02d}", "0000001"]
    for start, count in tables:
        fields.extend(str(start + cell) for cell in range(1, count + 1))
    return "|".join(fields) + "\n"


@pytest.fixture
def pl_result(monkeypatch, tmp_path):
    """Run get_pl_data over a synthetic archive, no HTTP; return a caller."""
    monkeypatch.setattr(pl_downloader.requests, "get",
                        lambda *a, **k: pytest.fail("must not hit the network"))
    monkeypatch.setattr(pd.DataFrame, "to_parquet",
                        lambda self, path, **k: self.to_pickle(path))
    monkeypatch.setattr(pd, "read_parquet", pd.read_pickle)

    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("cageo2020.pl", _geo_record())
        zf.writestr("ca000022020.pl", _segment_record(2, (3000, 71), (4000, 73), (6000, 3)))
    downloader = pl_downloader.PLFileDownloader(cache_dir=tmp_path)
    monkeypatch.setattr(downloader, "_download_archive",
                        lambda url, dest: dest.write_bytes(archive.getvalue()))
    monkeypatch.setattr(pl_downloader, "_default_downloader", downloader)

    def run(**kwargs):
        return pl_downloader.get_pl_data("CA", tables=["P3"], **kwargs)
    return run


def test_corrected_names_present_and_misspellings_absent_without_aliases(pl_result):
    # Falsifier: no output column uses a name absent from the 2020 PL field list.
    result = pl_result(include_deprecated_aliases=False)
    cols = set(result.columns)
    assert {"AIANHH", "AIHHTLI"} <= cols
    assert not (set(_MISSPELLED) & cols), f"misspelled names leaked: {set(_MISSPELLED) & cols}"


def test_deprecated_aliases_emitted_with_warning_by_default(pl_result):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = pl_result()  # default include_deprecated_aliases=True
    cols = set(result.columns)
    # Verified names present, and the old names returned as deprecated copies.
    assert {"AIANHH", "AIHHTLI"} <= cols
    assert {"AIESSION", "AESSION"} <= cols
    assert result["AIESSION"].equals(result["AIANHH"])
    assert result["AESSION"].equals(result["AIHHTLI"])
    dep = [w for w in caught if issubclass(w.category, DeprecationWarning)
           and "#1944" in str(w.message)]
    assert dep, "expected a DeprecationWarning naming the #1944 rename"
