"""End-to-end workflow smokes for the 9.0.0 re-architecture.

Each test exercises a whole user-facing workflow against the public API and
doubles as a minimal, copyable example:

* survey crosstab / BANNER chain + column-proportion significance
* reporting ``ReportSpec`` -> HTML and PDF via the siege reporting engine (#2298)
* geo GEOID algebra + Census-catalog family detection
* connector CRM domain models + cross-system dedup

These are deliberately small and offline — they prove the workflows import and
run coherently on the re-architected package, not that every edge case is
covered (dedicated unit tests do that).
"""
import pandas as pd
import pytest


# ---------------------------------------------------------------- survey ----
def test_survey_crosstab_banner_and_significance():
    from siege_utilities.survey.crosstab import build_chain, TableType
    from siege_utilities.survey.significance import column_proportion_test

    df = pd.DataFrame({
        "vote": (["D"] * 55 + ["R"] * 35 + ["I"] * 10) * 3,
        "region": (["North"] * 100) + (["South"] * 100) + (["West"] * 100),
        "weight": ([1.2] * 55 + [0.8] * 35 + [1.0] * 10) * 3,
    })

    chain = build_chain(df, "vote", ["region"], weight_var="weight",
                        table_type=TableType.CROSS_TAB)
    column_proportion_test(chain)
    assert set(chain.views) == {"region=North", "region=South", "region=West"}
    north = {v.metric: round(v.pct, 3) for v in chain.views["region=North"]}
    assert north == {"D": 0.635, "R": 0.269, "I": 0.096}

    banner = build_chain(df, "vote", ["region"], weight_var="weight",
                         table_type=TableType.BANNER)
    column_proportion_test(banner)
    assert banner.table_type is TableType.BANNER
    assert sum(len(cells) for cells in banner.views.values()) == 9


# ------------------------------------------------------------- reporting ----
def test_reporting_reportspec_html_and_pdf(tmp_path):
    pytest.importorskip("reportlab")
    from siege_utilities.reporting import ReportSpec
    from siege_utilities.reporting.pages.page_models import Argument, TableType

    table = pd.DataFrame({
        "Region": ["North", "South", "West"],
        "Dem %": [63.5, 58.2, 51.0],
        "Rep %": [26.9, 33.1, 40.4],
    })
    spec = ReportSpec(
        title="Vote Intent by Region",
        subtitle="Weighted survey crosstab",
        client_name="Siege Analytics",
        executive_summary="Democratic lead narrows moving west.",
        arguments=[Argument(
            headline="Regional split",
            narrative="Democratic share is strongest in the North.",
            table=table,
            table_type=TableType.CROSS_TAB,
        )],
    )

    html = spec.to_html()
    assert "<html" in html.lower()
    assert "Vote Intent by Region" in html

    pdf_path = spec.to_pdf(tmp_path / "report.pdf")
    data = (tmp_path / "report.pdf").read_bytes()
    assert str(pdf_path).endswith("report.pdf")
    assert data[:5] == b"%PDF-"
    assert len(data) > 1000


# ------------------------------------------------------------------- geo ----
def test_geo_geoid_and_census_catalog():
    from siege_utilities.geo.geoid_utils import (
        construct_geoid, parse_geoid, validate_geoid, normalize_geoid,
        extract_parent_geoid,
    )
    from siege_utilities.geo.census.catalog import (
        CensusCatalog, CensusTable, detect_topical_families, parse_table_id,
    )
    from siege_utilities.geo.census.catalog_docs import generate_catalog_markdown

    tract = construct_geoid("tract", state="01", county="073", tract="004900")
    assert tract == "01073004900"
    assert parse_geoid(tract, "tract") == {
        "state": "01", "county": "073", "tract": "004900"}
    assert validate_geoid(tract, "tract") is True
    assert normalize_geoid("1073", "county") == "01073"
    assert extract_parent_geoid(tract, "tract", "county") == "01073"
    assert parse_table_id("B19001A")["suffix"] == "A"

    tables = [
        CensusTable(table_id="B19001", label="Household Income", concept="Income"),
        CensusTable(table_id="B19013", label="Median Income", concept="Income"),
        CensusTable(table_id="B19025", label="Aggregate Income", concept="Income"),
    ]
    cat = CensusCatalog()
    cat.add_tables(tables)
    fams = detect_topical_families(tables, max_number_gap=100)
    for fam in fams:
        cat.add_family(fam)
    assert fams and fams[0].root_table_id == "B19001"
    assert {t.table_id for t in fams[0].tables} == {"B19001", "B19013", "B19025"}

    md = generate_catalog_markdown(cat, title="Smoke Catalog")
    assert "Smoke Catalog" in md


# ------------------------------------------------------------- connector ----
def test_connector_crm_models_and_dedup():
    from siege_utilities.connectors import (
        CRMContact, CRMAddress, crm_dedup_pipeline,
    )

    contact = CRMContact(
        id="003XX", first_name="Jane", last_name="Doe",
        email="jane@example.com",
        address=CRMAddress(city="Austin", state="TX", postal_code="78701"),
        source_system="salesforce", source_id="003XX",
    )
    assert contact.address.city == "Austin"

    sf = pd.DataFrame({
        "source_system": ["salesforce", "salesforce"],
        "source_id": ["1", "2"],
        "name": ["Jane Doe", "John Smith"],
    })
    hs = pd.DataFrame({
        "source_system": ["hubspot"],
        "source_id": ["A"],
        "name": ["Jane Doe"],
    })
    merged = crm_dedup_pipeline([sf, hs], name_columns=["name"])
    assert len(merged) == 3

    jane = merged[merged["normalized_name"] == "jane doe"]
    assert set(jane["source_system"]) == {"salesforce", "hubspot"}
    # the same person across two systems shares one name-candidate id
    assert jane["name_candidate_id"].nunique() == 1
