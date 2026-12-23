"""#1610 (defect 3) — NxGen fetch_case encodes case numbers; fetch_all won't scrape empty.

Before: `fetch_all(use_nxgen=True)` called `fetch_case("")` (scraping an
unfiltered listing), and `fetch_case` interpolated the case number into the
URL unencoded, so a `&` or `#` changed the query.
"""
from unittest.mock import MagicMock

import pytest

from siege_utilities.geo.providers.nlrb_clients import (
    NLRBDataClient,
    NLRBFetchResult,
    NLRBNxGenClient,
)


def _mock_session(text="<html><body>No results</body></html>"):
    session = MagicMock()
    resp = MagicMock()
    resp.text = text
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    return session


def test_fetch_case_url_encodes_special_characters():
    session = _mock_session()
    client = NLRBNxGenClient(session=session)
    client.fetch_case("05-CA-1&f[1]=x#frag")
    url = session.get.call_args[0][0]
    assert "%26" in url and "%23" in url      # & and # encoded
    assert "case_number%3A05-CA-1&" not in url  # raw & did not leak into query


def test_fetch_case_rejects_empty_case_number():
    client = NLRBNxGenClient(session=_mock_session())
    with pytest.raises(ValueError, match="non-empty case number"):
        client.fetch_case("")


def test_fetch_all_does_not_scrape_nxgen_with_empty_case():
    datagov = MagicMock()
    datagov.fetch_cases.return_value = NLRBFetchResult(source="datagov")
    labordata = MagicMock()
    labordata.fetch_cases.return_value = NLRBFetchResult(source="labordata")
    nxgen = MagicMock()

    client = NLRBDataClient(
        datagov_client=datagov, labordata_client=labordata,
        nxgen_client=nxgen, use_nxgen=True,
    )
    client.fetch_all()

    nxgen.fetch_case.assert_not_called()  # never called with "" (or at all) in bulk
