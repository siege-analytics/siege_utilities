"""End-to-end IRS SOI economic-data pipeline (#2657).

Exercises the public ``siege_utilities.economic.IRSSOIFiles`` surface as a real
workflow without hitting the network: resolve the canonical IRS download URL
for a tax year, parse an all-states SOI fixture CSV, apply the state filter,
and roll up a per-AGI-bracket return count -- an analysis outcome asserted
against hand-computed totals.

The fixture mirrors the real SOI schema (ZIPCODE / STATEFIPS / STATE / agi_stub
plus a count column). Closes the #2657 gap: ``economic`` was reachable only
through an isolated capability notebook, with no end-to-end asserted rig.
"""

from pathlib import Path

import pytest

from siege_utilities.economic import IRSSOIFiles


FIXTURE = (
    "STATEFIPS,STATE,ZIPCODE,agi_stub,N1,A00100\n"
    "6,CA,90001,1,100,5000\n"
    "6,CA,90001,2,80,12000\n"
    "6,CA,2,1,40,2000\n"
    "48,TX,73301,1,50,3000\n"
)


@pytest.fixture
def soi_csv(tmp_path: Path) -> Path:
    path = tmp_path / "19zpallagi.csv"
    path.write_text(FIXTURE, encoding="utf-8")
    return path


@pytest.mark.e2e
class TestEconomicSOIPipelineE2E:
    def test_url_for_resolves_canonical_irs_path(self):
        irs = IRSSOIFiles()
        assert irs.url_for(2019) == "https://www.irs.gov/pub/irs-soi/19zpallagi.csv"
        assert irs.url_for(2021) == "https://www.irs.gov/pub/irs-soi/21zpallagi.csv"

    def test_parse_normalizes_geographic_keys(self, soi_csv: Path):
        irs = IRSSOIFiles()
        df = irs.parse(soi_csv)
        assert df.shape == (4, 6)
        # ZIP padded to 5 and STATEFIPS to 2, both kept as strings.
        assert df["ZIPCODE"].tolist() == ["90001", "90001", "00002", "73301"]
        assert df["STATEFIPS"].tolist() == ["06", "06", "06", "48"]
        assert df["ZIPCODE"].dtype == object

    def test_state_filter_then_bracket_rollup(self, soi_csv: Path):
        irs = IRSSOIFiles()
        # Case-insensitive state filter keeps only the three CA rows.
        ca = irs.parse(soi_csv, state_abbrev="ca")
        assert len(ca) == 3
        assert ca["STATE"].unique().tolist() == ["CA"]

        # Roll up return counts per AGI bracket -- the analysis outcome.
        by_bracket = ca.groupby("agi_stub")["N1"].sum().to_dict()
        assert by_bracket == {1: 140, 2: 80}
        assert ca["N1"].sum() == 220
