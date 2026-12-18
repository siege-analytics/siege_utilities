"""Regression tests for the NAICS/SOC crosswalk defects (#1566).

crosswalk_naics is now backed by the full bundled Census concordance (not a
5-entry hand-table that returned every other code "unchanged"); parse_soc
distinguishes minor groups; _get_naics treats a missing code as ''.
"""

import csv

import pytest

from siege_utilities.reference import naics_soc_crosswalk as nc
from siege_utilities.reference.naics_soc_crosswalk import (
    crosswalk_naics,
    parse_soc,
    group_by_naics_sector,
)


class TestCrosswalkBackedByConcordance:
    def test_renumbered_subsector_not_returned_unchanged(self):
        # 511110 does not exist in 2022; pre-fix it was returned as ['511110'].
        assert crosswalk_naics("511110") == ["513110"]
        assert crosswalk_naics("452311") == ["455211"]

    def test_split_preserved_as_list(self):
        # The issue's single "517112" hint is partial — the concordance splits.
        assert crosswalk_naics("517312") == ["517112", "517122"]
        assert len(crosswalk_naics("519130")) == 8  # 8-way split incl. 513xxx

    def test_2012_to_2017(self):
        assert crosswalk_naics("517210", 2012, 2017) == ["517312"]

    def test_unchanged_code_round_trips(self):
        assert crosswalk_naics("423990") == ["423990"]

    def test_unknown_code_warns_and_passes_through(self, caplog):
        import logging
        with caplog.at_level(logging.WARNING):
            assert crosswalk_naics("999999") == ["999999"]
        assert any("not found" in r.message for r in caplog.records)


class TestParseSOCLevels:
    @pytest.mark.parametrize("code,level", [
        ("11-0000", "major"),
        ("11-1000", "minor"),   # pre-fix: mislabelled "broad"
        ("11-1010", "broad"),
        ("11-1011", "detailed"),
    ])
    def test_levels(self, code, level):
        assert parse_soc(code).level == level


class TestGetNaicsMissing:
    def test_none_groups_under_empty_not_No(self):
        groups = group_by_naics_sector([{"naics_code": None}, {"naics_code": "622110"}])
        assert set(groups) == {"", "62"}
        assert "No" not in groups

    def test_nan_groups_under_empty(self):
        groups = group_by_naics_sector([{"naics_code": float("nan")}])
        assert set(groups) == {""}


class TestConcordanceIntegrity:
    """A bundled data file must CONFIRM, not silently BE, the answer (hub guard)."""

    @pytest.mark.parametrize("from_year,to_year", [(2017, 2022), (2012, 2017)])
    def test_loaded_dict_round_trips_csv_and_shapes(self, from_year, to_year):
        mapping = nc._load_concordance(from_year, to_year)
        path = nc._DATA_DIR / nc._CONCORDANCE_FILES[(from_year, to_year)]
        with open(path, newline="", encoding="utf-8") as fh:
            reader = csv.reader(r for r in fh if not r.startswith("#"))
            assert next(reader) == ["from_code", "to_code"]
            csv_rows = sum(1 for _ in reader)
        # Row count round-trips: total mapped targets == CSV data rows.
        assert sum(len(v) for v in mapping.values()) == csv_rows
        # Every value is a non-empty list of 6-digit NAICS strings.
        for frm, tos in mapping.items():
            assert frm.isdigit() and len(frm) == 6
            assert tos, f"{frm} maps to an empty list"
            assert all(t.isdigit() and len(t) == 6 for t in tos)
