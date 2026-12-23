"""#2408 — Dynamics upsert returns record GUIDs; HubSpot validates path sinks.

- Dynamics `_batch_upsert` populated created/updated ids with the match-field
  VALUE instead of the record GUID, breaking the UpsertResult contract every
  other connector satisfies. It now extracts the GUID from the response part.
- HubSpot imported no identifier validator, so its REST-path sinks interpolated
  object_type / record_id / association segments unvalidated. They now validate
  as path segments (the digit/hyphen-tolerant guard — HubSpot custom object
  type ids like "2-12345" must still pass).
"""
from unittest.mock import Mock

import pandas as pd
import pytest

import siege_utilities.connectors.dynamics as dynamics_module
from tests.crm_connector_factories import batch_response, connector, record_test_thread_sleeps


# --------------------------------------------------------------------------
# #2408(1) — Dynamics upsert created_ids are record GUIDs, not match values
# --------------------------------------------------------------------------

def _created_with_id(guid):
    url = f"https://dynamics.example.test/api/data/v9.2/contacts({guid})"
    return batch_response([(1, 201, {"@odata.id": url, "contactid": guid})])


def test_dynamics_upsert_created_ids_are_guids_not_match_values(monkeypatch):
    monkeypatch.setattr(dynamics_module, "BATCH_SIZE", 1)
    record_test_thread_sleeps(monkeypatch)
    c = connector("dynamics")
    frame = pd.DataFrame([
        {"emailaddress1": "a@x.test"},
        {"emailaddress1": "b@x.test"},
    ])
    g1 = "11111111-1111-1111-1111-111111111111"
    g2 = "22222222-2222-2222-2222-222222222222"
    c._session.post = Mock(side_effect=[_created_with_id(g1), _created_with_id(g2)])

    result = c.upsert_records("contacts", frame, "emailaddress1")

    assert result.success_count == 2
    assert result.created_ids == [g1, g2]  # GUIDs, not ["a@x.test", "b@x.test"]


def test_dynamics_upsert_falls_back_to_match_value_without_id(monkeypatch):
    """When the part carries no parseable id, the documented fallback holds."""
    monkeypatch.setattr(dynamics_module, "BATCH_SIZE", 1)
    record_test_thread_sleeps(monkeypatch)
    c = connector("dynamics")
    frame = pd.DataFrame([{"key": "a"}])
    c._session.post = Mock(side_effect=[batch_response([(1, 201, {})])])

    result = c.upsert_records("contacts", frame, "key")
    assert result.created_ids == ["a"]


# --------------------------------------------------------------------------
# #2408(2) — HubSpot path sinks validate interpolated segments
# --------------------------------------------------------------------------

# Only values that break out of the path segment or navigate the path. HubSpot
# ids are otherwise varied (e.g. "Z7q!9xA"), so punctuation like ! ; is allowed.
BAD_SEGMENTS = [
    "contacts/../../limits",
    "contacts WHERE x",
    "../describe",
    "id)/associations/x?y=",
    "..",
    "",
]


def _boom(c, monkeypatch):
    def fail(*a, **k):
        raise AssertionError("request issued before identifier validation")
    monkeypatch.setattr(c, "request", fail)


@pytest.mark.parametrize("bad", BAD_SEGMENTS)
def test_hubspot_create_record_rejects_bad_object_type(monkeypatch, bad):
    c = connector("hubspot")
    _boom(c, monkeypatch)
    with pytest.raises(ValueError, match="path segment"):
        c.create_record(bad, {"name": "x"})


@pytest.mark.parametrize("bad", BAD_SEGMENTS)
def test_hubspot_update_record_rejects_bad_record_id(monkeypatch, bad):
    c = connector("hubspot")
    _boom(c, monkeypatch)
    with pytest.raises(ValueError, match="path segment"):
        c.update_record("contacts", bad, {"name": "x"})


@pytest.mark.parametrize("bad", BAD_SEGMENTS)
def test_hubspot_create_association_rejects_bad_segment(monkeypatch, bad):
    c = connector("hubspot")
    _boom(c, monkeypatch)
    with pytest.raises(ValueError, match="path segment"):
        c.create_association(bad, "1", "companies", "2")


def test_hubspot_accepts_custom_object_type_id(monkeypatch):
    """A HubSpot custom object-type id ("2-12345") must still be accepted."""
    c = connector("hubspot")
    calls = []
    monkeypatch.setattr(c, "request", lambda *a, **k: calls.append((a, k)) or {"id": "9"})
    assert c.create_record("2-12345", {"name": "x"}) == "9"
    assert "2-12345" in calls[0][0][1]  # object_type reached the path


def test_hubspot_accepts_varied_public_id_with_punctuation(monkeypatch):
    """A HubSpot public id with '!' (e.g. Z7q!9xA) must reach the request."""
    c = connector("hubspot")
    calls = []
    monkeypatch.setattr(c, "request", lambda *a, **k: calls.append((a, k)) or None)
    c.create_association("contacts", "Z7q!9xA", "companies", "ordinary")
    assert any("Z7q!9xA" in a[1] for a, _ in calls)  # id reached the path
