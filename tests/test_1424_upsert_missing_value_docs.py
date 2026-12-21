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
    ("non-JSON scalars are sent as strings",
     "such as infinity or a ``Decimal``, is sent as its string form"),
]

# How each connector treats a failed request other than the sanitizer cases.
OTHER_FAILURE_PHRASES = {
    ConnectorProtocol: "depends on the connector",
    SalesforceConnector: "failed step of a Bulk job raises for the whole call",
    HubSpotConnector: "reported as failures in the returned",
    ZohoConnector: "reported as failures in the returned",
    DynamicsConnector: "reported as failures in the returned",
}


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


@pytest.mark.parametrize("owner", UPSERT_OWNERS, ids=lambda owner: owner.__name__)
def test_upsert_raises_section_is_complete(owner):
    raises = _doc(owner).split("Raises:", 1)[1]
    # Auth and rate-limit errors stop the whole call in every connector.
    assert "ConnectorAuthError: " in raises and "raised for the whole call" in raises
    assert "ConnectorRateLimitError: " in raises
    # The sanitizer cases, named precisely rather than "cannot be represented".
    assert "nesting too deep to encode" in raises
    assert "cannot be represented as JSON" not in raises
    # What happens to any other failed request differs by connector.
    assert OTHER_FAILURE_PHRASES[owner] in raises


def test_non_json_scalars_are_sent_as_strings_as_documented():
    from decimal import Decimal

    from siege_utilities.connectors._protocol import sanitize_record

    assert sanitize_record({"x": float("inf"), "d": Decimal("1.50")}) == {"x": "inf", "d": "1.50"}


def test_salesforce_docstring_states_bulk_csv_blank_cells():
    doc = _doc(SalesforceConnector)
    assert "keeps every column header and writes a blank cell" in doc
    assert "before the job is created" in doc


def test_salesforce_docstring_states_nested_values_are_json_on_both_paths():
    doc = _doc(SalesforceConnector)
    assert "Nested values are sent as JSON on both paths" in doc
    assert "serialized into its cell as JSON text matching the Composite path" in doc
    assert '``{"Ref__c": "a", "Other": null}``' in doc
    assert "becomes ``[1, null, null]``" in doc


def test_salesforce_bulk_csv_cell_is_json_for_nested_values_matching_the_docstring():
    """Pins what the Bulk path writes: JSON text for nested values (#2120),
    matching the Composite path, as the docstring states."""
    nested = pd.DataFrame({"Ext__c": ["k1"], "Account": [{"Ref__c": "a", "Other": None}]})
    listed = pd.DataFrame({"Ext__c": ["k1"], "Tags": [[1, None, float("nan")]]})

    nested_rows = list(csv.reader(io.StringIO(SalesforceConnector._dataframe_to_csv(nested))))
    listed_rows = list(csv.reader(io.StringIO(SalesforceConnector._dataframe_to_csv(listed))))

    assert nested_rows == [["Ext__c", "Account"], ["k1", '{"Ref__c": "a", "Other": null}']]
    assert listed_rows == [["Ext__c", "Tags"], ["k1", "[1, null, null]"]]
