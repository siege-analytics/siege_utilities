"""#2120: Salesforce Bulk upsert must serialize nested dict/list CSV cells as
JSON, matching the Composite path — not as Python repr text.

``_dataframe_to_csv`` built the Bulk CSV with ``csv.DictWriter``, which calls
``str()`` on each value. A nested dict/list therefore landed in its cell as
Python repr (``{'Ref__c': 'a', 'Other': None}``, ``[1, None, None]``), which is
not JSON (``json.loads`` fails, ``None`` not ``null``). The Composite path for
the same frame sends JSON. So whether a nested value reached Salesforce as JSON
or as Python text depended only on the row count. The Bulk path now serializes
nested containers with ``json.dumps(..., allow_nan=False)``, matching Composite.
"""

import csv
import io
import json

import pandas as pd

from siege_utilities.connectors._protocol import sanitize_record
from siege_utilities.connectors.salesforce import SalesforceConnector


def _cells(df):
    rows = list(csv.reader(io.StringIO(SalesforceConnector._dataframe_to_csv(df))))
    header, data = rows[0], rows[1]
    return dict(zip(header, data))


def test_bulk_csv_nested_dict_cell_is_json_matching_composite():
    df = pd.DataFrame({"Ext__c": ["k1"], "Account": [{"Ref__c": "a", "Other": None}]})
    cell = _cells(df)["Account"]
    # JSON, not Python text: parseable and null (not None).
    assert json.loads(cell) == {"Ref__c": "a", "Other": None}
    assert "null" in cell and "None" not in cell
    # Equivalent to the value the Composite path sends (its sanitized record).
    composite_value = sanitize_record({"Ext__c": "k1", "Account": {"Ref__c": "a", "Other": None}})["Account"]
    assert json.loads(cell) == composite_value


def test_bulk_csv_nested_list_cell_is_json_matching_composite():
    df = pd.DataFrame({"Ext__c": ["k1"], "Tags": [[1, None, float("nan")]]})
    cell = _cells(df)["Tags"]
    # NaN already normalized to null by sanitize_record; the whole list is JSON.
    assert json.loads(cell) == [1, None, None]
    assert cell.count("null") == 2 and "None" not in cell and "nan" not in cell
    composite_value = sanitize_record({"Ext__c": "k1", "Tags": [1, None, float("nan")]})["Tags"]
    assert json.loads(cell) == composite_value


def test_bulk_csv_scalar_cells_unchanged():
    # Plain scalars keep their plain CSV form (not JSON-wrapped string quotes).
    df = pd.DataFrame({"Ext__c": ["k1"], "Name": ["Acme"], "Count": [3]})
    cells = _cells(df)
    assert cells == {"Ext__c": "k1", "Name": "Acme", "Count": "3"}
