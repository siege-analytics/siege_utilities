"""Each public upsert_records docstring states the missing-value policy (#1424).

The behaviour is pinned by test_connector_upsert_sanitization.py and
test_connector_record_sanitizer.py. These checks keep the caller-facing
documentation of that behaviour from silently disappearing.
"""

import inspect
import re

import pytest

from siege_utilities.connectors._protocol import ConnectorProtocol
from siege_utilities.connectors.dynamics import DynamicsConnector
from siege_utilities.connectors.hubspot import HubSpotConnector
from siege_utilities.connectors.salesforce import SalesforceConnector
from siege_utilities.connectors.zoho import ZohoConnector

UPSERT_OWNERS = [
    ConnectorProtocol,
    SalesforceConnector,
    HubSpotConnector,
    ZohoConnector,
    DynamicsConnector,
]

# One entry per policy clause: (clause, phrase that must appear).
POLICY_PHRASES = [
    ("top-level missing values are listed", "``None``, NaN, NaT or ``pd.NA``"),
    ("top-level missing values are omitted", "is omitted from that record"),
    ("omission does not clear the field", "does not clear it"),
    ("how to send a null instead", "update_record(object_type, record_id, {"),
    ("clearing is provider/field dependent", "that clears the"),
    ("pandas may coerce None to NaN", "Pandas dtype coercion"),
    ("nested None is sent as JSON null", "explicit ``None`` is sent as JSON null"),
    ("nested missing sentinels raise", "raises :class:`ConnectorError` before any"),
    ("missing list items stay in place", "Missing list items are sent as null in place"),
    ("dates become ISO 8601", "ISO 8601"),
    ("numpy scalars become native", "numpy scalars as native Python values"),
]


def _doc(owner):
    doc = inspect.getdoc(owner.upsert_records)
    assert doc, f"{owner.__name__}.upsert_records has no docstring"
    return re.sub(r"\s+", " ", doc)


@pytest.mark.parametrize("owner", UPSERT_OWNERS, ids=lambda owner: owner.__name__)
@pytest.mark.parametrize("clause,phrase", POLICY_PHRASES, ids=[c for c, _ in POLICY_PHRASES])
def test_upsert_docstring_states_missing_value_policy(owner, clause, phrase):
    assert phrase in _doc(owner), (
        f"{owner.__name__}.upsert_records docstring no longer states: {clause}"
    )


@pytest.mark.parametrize("owner", UPSERT_OWNERS, ids=lambda owner: owner.__name__)
def test_upsert_docstring_lists_connector_error(owner):
    raises = _doc(owner).split("Raises:", 1)
    assert len(raises) == 2, f"{owner.__name__}.upsert_records has no Raises section"
    assert "ConnectorError:" in raises[1]


def test_salesforce_docstring_states_bulk_csv_blank_cells():
    doc = _doc(SalesforceConnector)
    assert "keeps every column header and writes a blank cell" in doc
    assert "before the job is created" in doc
