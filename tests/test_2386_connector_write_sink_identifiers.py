"""#2386: single-record CRM write sinks must validate interpolated identifiers.

``create_record``/``update_record`` (and Zoho ``upsert_records``) interpolate
``object_type`` and ``record_id`` into REST paths. The bulk upsert sinks were
hardened (#2227 Dynamics, #2228 Salesforce) but these single-record sinks were
not, so a path/query/OData-navigation delimiter could break out of the path
segment. Validation now happens before any request is issued.
"""
import pandas as pd
import pytest

from tests.crm_connector_factories import connector


# Each would break out of the path segment if interpolated unvalidated.
BAD_OBJECT_TYPES = [
    "Account/../../limits",
    "Account WHERE Id!=null",
    "Account;DROP",
    "Account Name",
    "../describe",
    "contacts)/primarycontactid/$ref?$x=",
    "",
]

# Record ids may start with a digit or contain hyphens (GUIDs), but these
# break out of the path.
BAD_RECORD_IDS = [
    "id)/primarycontactid/$ref?$x=",
    "../../../limits",
    "id with space",
    "id/sub",
    "id;DROP",
    "",
]


def _no_request_should_fire(c, monkeypatch):
    """Patch ``request`` to fail loudly: validation must reject first."""
    def _boom(*args, **kwargs):
        raise AssertionError("request issued before identifier validation")
    monkeypatch.setattr(c, "request", _boom)


@pytest.mark.parametrize("provider", ["salesforce", "zoho", "dynamics"])
@pytest.mark.parametrize("bad", BAD_OBJECT_TYPES)
def test_create_record_rejects_bad_object_type(monkeypatch, provider, bad):
    c = connector(provider)
    _no_request_should_fire(c, monkeypatch)
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.create_record(bad, {"Name": "x"})


@pytest.mark.parametrize("provider", ["salesforce", "zoho", "dynamics"])
@pytest.mark.parametrize("bad", BAD_OBJECT_TYPES)
def test_update_record_rejects_bad_object_type(monkeypatch, provider, bad):
    c = connector(provider)
    _no_request_should_fire(c, monkeypatch)
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.update_record(bad, "00000000-0000-0000-0000-000000000001", {"Name": "x"})


@pytest.mark.parametrize("provider", ["salesforce", "dynamics"])
@pytest.mark.parametrize("bad", BAD_RECORD_IDS)
def test_update_record_rejects_bad_record_id(monkeypatch, provider, bad):
    # Salesforce and Dynamics interpolate record_id into the path; Zoho sends
    # it in the body, so it is not path-injectable there.
    c = connector(provider)
    _no_request_should_fire(c, monkeypatch)
    with pytest.raises(ValueError, match="Invalid CRM record id"):
        c.update_record("contacts", bad, {"Name": "x"})


@pytest.mark.parametrize("bad", BAD_OBJECT_TYPES)
def test_zoho_upsert_rejects_bad_object_type(monkeypatch, bad):
    c = connector("zoho")
    _no_request_should_fire(c, monkeypatch)
    df = pd.DataFrame([{"Email": "a@b.test", "Name": "x"}])
    with pytest.raises(ValueError, match="Invalid CRM identifier"):
        c.upsert_records(bad, df, "Email")


@pytest.mark.parametrize("provider,good_id", [
    ("salesforce", "001xx000003DGb2AAG"),  # 18-char alphanumeric
    ("dynamics", "00000000-0000-0000-0000-000000000001"),  # GUID with hyphens
])
def test_valid_identifiers_reach_request(monkeypatch, provider, good_id):
    """A legitimate object_type/record_id passes validation and issues a PATCH."""
    c = connector(provider)
    calls = []
    monkeypatch.setattr(c, "request", lambda *a, **k: calls.append((a, k)) or {})
    assert c.update_record("contacts", good_id, {"Name": "x"}) is True
    assert len(calls) == 1
    assert good_id in calls[0][0][1]  # record_id present in the built path
