"""Each public upsert_records docstring states the missing-value policy (#1424).

The behaviour is pinned by test_connector_upsert_sanitization.py and
test_connector_record_sanitizer.py. These checks keep the caller-facing
documentation of that behaviour from silently disappearing.
"""

import csv
import inspect
import io
import re

import pandas as pd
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
    ("omitted fields are not sent", "so the upsert does not send the"),
    ("how to send a null instead", "update_record(object_type, record_id, {"),
    ("clearing is provider/field dependent", "that clears the"),
    ("clearing depends on the provider or field", "depends on the"),
    ("pandas may coerce None to NaN", "Pandas dtype coercion"),
    ("nested None is sent as JSON null", "explicit ``None`` is sent as JSON null"),
    ("nested missing sentinels raise",
     "a NaN, NaT or ``pd.NA`` raises :class:`ConnectorError` before any upsert request"),
    ("missing list items stay in place", "list items are sent as null in place"),
    ("dates become ISO 8601", "Dates and timestamps are sent as ISO 8601 strings"),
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


def test_salesforce_docstring_limits_json_null_to_the_composite_path():
    doc = _doc(SalesforceConnector)
    assert "The Composite path sends JSON" in doc
    assert "a nested dict or list is written into its cell as Python text, not JSON" in doc
    assert "``{'Ref__c': 'a', 'Other': None}``" in doc
    assert "becomes ``[1, None, None]``" in doc


def test_salesforce_bulk_csv_cell_text_for_nested_values_matches_the_docstring():
    """Pins what the Bulk path writes today, as the docstring states it; it is
    Python text, not JSON."""
    nested = pd.DataFrame({"Ext__c": ["k1"], "Account": [{"Ref__c": "a", "Other": None}]})
    listed = pd.DataFrame({"Ext__c": ["k1"], "Tags": [[1, None, float("nan")]]})

    nested_rows = list(csv.reader(io.StringIO(SalesforceConnector._dataframe_to_csv(nested))))
    listed_rows = list(csv.reader(io.StringIO(SalesforceConnector._dataframe_to_csv(listed))))

    assert nested_rows == [["Ext__c", "Account"], ["k1", "{'Ref__c': 'a', 'Other': None}"]]
    assert listed_rows == [["Ext__c", "Tags"], ["k1", "[1, None, None]"]]
