"""#1610 (defect 2) — NLRB reconcile dedupe no longer collapses distinct records.

Before: ULP charges keyed on `case_number + allegation[:50]` (charges sharing a
long allegation prefix collapsed) and elections on `case_number + tally_date`
(every election with a missing tally_date collapsed), and dedupe ran within a
single source too.
"""
from unittest.mock import MagicMock

from siege_utilities.geo.providers.nlrb_clients import (
    ElectionRecord,
    NLRBDataClient,
    NLRBFetchResult,
    ULPRecord,
)

# Two real allegations that share far more than 50 characters.
_PREFIX = "8(a)(1) Coercive Statements (Threats, Promises of Benefits, etc.)"
assert len(_PREFIX) > 50


def _client():
    return NLRBDataClient(datagov_client=MagicMock(), labordata_client=MagicMock())


def test_ulp_sharing_50char_prefix_not_collapsed():
    r = NLRBFetchResult(source="labordata", ulp_charges=[
        ULPRecord("05-CA-1", allegation=_PREFIX + " variant A", source="labordata"),
        ULPRecord("05-CA-1", allegation=_PREFIX + " variant B", source="labordata"),
    ])
    merged = _client()._reconcile([r])
    assert len(merged.ulp_charges) == 2


def test_elections_missing_tally_date_not_collapsed():
    r = NLRBFetchResult(source="labordata", elections=[
        ElectionRecord("05-RC-1", tally_date=None, union_name="A", votes_for=10),
        ElectionRecord("05-RC-1", tally_date=None, union_name="B", votes_for=20),
    ])
    merged = _client()._reconcile([r])
    assert len(merged.elections) == 2


def test_identical_ulp_within_one_source_both_kept():
    r = NLRBFetchResult(source="labordata", ulp_charges=[
        ULPRecord("05-CA-1", allegation="X", source="labordata"),
        ULPRecord("05-CA-1", allegation="X", source="labordata"),
    ])
    merged = _client()._reconcile([r])
    assert len(merged.ulp_charges) == 2  # never dedupe within one source


def test_cross_source_distinct_ulps_sharing_prefix_both_kept():
    # Isolates the key-precision fix: two DISTINCT charges that share their
    # first 50 chars, one per source. A truncated key would collapse them
    # across sources to one; the full-allegation key keeps both.
    hi = NLRBFetchResult(source="labordata", ulp_charges=[
        ULPRecord("05-CA-1", allegation=_PREFIX + " variant A", source="labordata"),
    ])
    lo = NLRBFetchResult(source="datagov", ulp_charges=[
        ULPRecord("05-CA-1", allegation=_PREFIX + " variant B", source="datagov"),
    ])
    merged = _client()._reconcile([hi, lo])
    assert len(merged.ulp_charges) == 2


def test_cross_source_duplicate_ulp_deduped_prefers_priority():
    hi = NLRBFetchResult(source="labordata",
                         ulp_charges=[ULPRecord("05-CA-1", allegation="X", source="labordata")])
    lo = NLRBFetchResult(source="datagov",
                         ulp_charges=[ULPRecord("05-CA-1", allegation="X", source="datagov")])
    merged = _client()._reconcile([hi, lo])
    assert len(merged.ulp_charges) == 1
    assert merged.ulp_charges[0].source == "labordata"  # higher-priority copy kept
