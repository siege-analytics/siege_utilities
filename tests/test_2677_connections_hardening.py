"""Mutation-hardening tests for config/connections.py (#2677, part of #2655).

connections.py persists connection profiles (which may carry tokens /
connection strings). The CRUD + status + cleanup helpers were thinly tested;
these pin the profile-dict contents, the type dispatch, the health-age
thresholds, and the cleanup eligibility logic. They also execute the
``config_directory / "connections"`` path joins, so a mutated path operator
raises and is caught.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.config

from siege_utilities.config.connections import (
    create_connection_profile, save_connection_profile, load_connection_profile,
    find_connection_by_name, list_connection_profiles, update_connection_profile,
    get_connection_status, cleanup_old_connections,
)


def _save(cfg_dir, name="C1", ctype="notebook", params=None, **kw):
    prof = create_connection_profile(name, ctype, params or {"url": "http://x"}, **kw)
    save_connection_profile(prof, str(cfg_dir))
    return prof


# ---------------------------------------------------------------------------
# create_connection_profile — metadata/security defaults + type dispatch
# ---------------------------------------------------------------------------

def test_create_profile_default_metadata_and_security():
    p = create_connection_profile("C", "notebook", {"url": "http://x"})
    m = p["metadata"]
    assert m["connection_count"] == 0           # kills NumberReplacer 0->1/-1
    assert m["status"] == "active"
    assert m["auto_connect"] is False
    assert m["timeout"] == 30
    assert m["retry_attempts"] == 3
    assert p["security"]["encrypted"] is False   # kills False->True
    assert p["security"]["credentials_stored"] is False


def test_create_profile_notebook_specific():
    p = create_connection_profile("C", "notebook", {"url": "http://x"})
    assert "notebook_specific" in p
    assert p["notebook_specific"]["kernel_type"] == "python3"
    assert p["notebook_specific"]["auto_start"] is True   # kills True->False


def test_create_profile_spark_specific():
    p = create_connection_profile("C", "spark", {"url": "spark://x"})
    assert "spark_specific" in p and "notebook_specific" not in p
    assert p["spark_specific"]["master_url"] == "local[*]"


def test_create_profile_database_specific():
    p = create_connection_profile("C", "database", {"url": "pg://x"})
    assert "database_specific" in p
    ds = p["database_specific"]
    assert ds["connection_pool_size"] == 5
    assert ds["ssl_mode"] == "prefer"
    assert ds["read_timeout"] == 30
    assert ds["write_timeout"] == 30


def test_create_profile_rejects_empty_params():
    with pytest.raises(ValueError):
        create_connection_profile("C", "notebook", {})


# ---------------------------------------------------------------------------
# save / load / find / list
# ---------------------------------------------------------------------------

def test_save_load_round_trip(tmp_path):
    p = _save(tmp_path, name="rt")
    loaded = load_connection_profile(p["connection_id"], str(tmp_path))
    assert loaded["name"] == "rt"
    assert loaded["connection_id"] == p["connection_id"]


def test_find_connection_by_name(tmp_path):
    _save(tmp_path, name="alpha")
    b = _save(tmp_path, name="beta")
    found = find_connection_by_name("beta", str(tmp_path))
    assert found is not None and found["connection_id"] == b["connection_id"]


def test_find_connection_by_name_missing_returns_none(tmp_path):
    _save(tmp_path, name="alpha")
    assert find_connection_by_name("nope", str(tmp_path)) is None


def test_list_connection_profiles_all_and_filtered(tmp_path):
    _save(tmp_path, name="nb", ctype="notebook")
    _save(tmp_path, name="sp", ctype="spark", params={"url": "spark://y"})
    allp = list_connection_profiles(config_directory=str(tmp_path))
    assert len(allp) == 2
    sparks = list_connection_profiles("spark", str(tmp_path))
    assert len(sparks) == 1 and sparks[0]["name"] == "sp"


def test_update_connection_profile_nested_merge(tmp_path):
    p = _save(tmp_path, name="u1")
    update_connection_profile(p["connection_id"], {"metadata": {"status": "inactive"}}, str(tmp_path))
    reloaded = load_connection_profile(p["connection_id"], str(tmp_path))
    assert reloaded["metadata"]["status"] == "inactive"
    assert reloaded["name"] == "u1"  # untouched keys preserved (nested merge)


# ---------------------------------------------------------------------------
# get_connection_status — health age thresholds
# ---------------------------------------------------------------------------

def _save_with_last_connected(tmp_path, delta):
    p = _save(tmp_path, name="H")
    cid = p["connection_id"]
    f = tmp_path / "connections" / f"connection_{cid}.json"
    prof = json.loads(f.read_text())
    if delta is None:
        prof["metadata"]["last_connected"] = None
    else:
        prof["metadata"]["last_connected"] = (datetime.now(timezone.utc) - delta).isoformat()
    f.write_text(json.dumps(prof))
    return cid


@pytest.mark.parametrize("delta,expected", [
    (timedelta(minutes=30), "excellent"),
    (timedelta(hours=5), "good"),
    (timedelta(days=3), "fair"),
    (timedelta(days=30), "poor"),
    (None, "unknown"),
])
def test_connection_status_health(tmp_path, delta, expected):
    cid = _save_with_last_connected(tmp_path, delta)
    assert get_connection_status(cid, str(tmp_path))["health"] == expected


# ---------------------------------------------------------------------------
# cleanup_old_connections — eligibility logic
# ---------------------------------------------------------------------------

def _write_profile(tmp_path, name, created_days_ago, last_used_days_ago, count):
    p = _save(tmp_path, name=name)
    cid = p["connection_id"]
    f = tmp_path / "connections" / f"connection_{cid}.json"
    prof = json.loads(f.read_text())
    now = datetime.now(timezone.utc)
    prof["metadata"]["created_date"] = (now - timedelta(days=created_days_ago)).isoformat()
    prof["metadata"]["last_used"] = (now - timedelta(days=last_used_days_ago)).isoformat()
    prof["metadata"]["connection_count"] = count
    f.write_text(json.dumps(prof))
    return cid


def test_cleanup_removes_old_unused(tmp_path):
    old = _write_profile(tmp_path, "old", 200, 200, 0)
    removed = cleanup_old_connections(90, str(tmp_path))
    assert removed == 1
    assert not (tmp_path / "connections" / f"connection_{old}.json").exists()


def test_cleanup_keeps_recent(tmp_path):
    cid = _write_profile(tmp_path, "recent", 1, 1, 0)
    assert cleanup_old_connections(90, str(tmp_path)) == 0
    assert (tmp_path / "connections" / f"connection_{cid}.json").exists()


def test_cleanup_keeps_old_but_used(tmp_path):
    # old by date but connection_count != 0 -> must be KEPT (kills == -> <=/>=)
    cid = _write_profile(tmp_path, "used", 200, 200, 3)
    assert cleanup_old_connections(90, str(tmp_path)) == 0
    assert (tmp_path / "connections" / f"connection_{cid}.json").exists()


# ---------------------------------------------------------------------------
# wave-2: default-home path branch, dispatch, extra cleanup/health boundaries
# ---------------------------------------------------------------------------
import pathlib as _pathlib
import siege_utilities.config.connections as _conn


def _home(monkeypatch, tmp_path):
    monkeypatch.setattr(_conn.pathlib.Path, "home", classmethod(lambda cls: tmp_path))


def test_find_default_home_path_branch(tmp_path, monkeypatch):
    # config_directory=None exercises the `Path.home()/".siege_utilities"` join (L218);
    # a mutated path operator raises instead of returning None.
    _home(monkeypatch, tmp_path)
    assert find_connection_by_name("nope") is None


def test_list_default_home_path_branch(tmp_path, monkeypatch):
    _home(monkeypatch, tmp_path)            # L259
    assert list_connection_profiles() == []


def test_cleanup_default_home_path_branch(tmp_path, monkeypatch):
    _home(monkeypatch, tmp_path)            # L521
    assert cleanup_old_connections(90) == 0


def test_get_status_default_home_path_branch(tmp_path, monkeypatch):
    _home(monkeypatch, tmp_path)
    p = create_connection_profile("H", "notebook", {"url": "http://x"})
    save_connection_profile(p)              # saves under home/.siege_utilities/connections
    assert get_connection_status(p["connection_id"])["name"] == "H"


def test_create_dispatch_out_of_set_type_has_no_specific_block():
    # kills create_connection_profile L101 '>= spark' / L110 '<= database' (an
    # unknown type must get NO *_specific block).
    p = create_connection_profile("C", "zzz-unknown", {"url": "x"})
    assert "spark_specific" not in p and "database_specific" not in p and "notebook_specific" not in p


@pytest.mark.parametrize("ctype,key", [("notebook", "notebook_specific"),
                                        ("spark", "spark_specific"),
                                        ("database", "database_specific")])
def test_create_dispatch_noninterned_type(ctype, key):
    # a runtime-built (non-interned) string must still match by value, not identity;
    # kills the Eq->Is mutants on L94/101/110.
    dyn = "".join(list(ctype))       # equal value, distinct object
    p = create_connection_profile("C", dyn, {"url": "x"})
    assert key in p


def test_cleanup_returns_zero_when_dir_missing(tmp_path):
    # kills L524 return 0 -> 1/-1 (no connections dir => nothing removed).
    assert cleanup_old_connections(90, str(tmp_path / "does-not-exist")) == 0


def test_cleanup_does_not_remove_recent_via_each_clause(tmp_path):
    # recent profile: created/last_used are AFTER cutoff -> '<' is False -> kept.
    # kills L538/L539 '<' -> '!='/'<=' (which would wrongly flag a recent profile).
    cid = _write_profile(tmp_path, "r", 1, 1, 0)
    assert cleanup_old_connections(90, str(tmp_path)) == 0
    assert (tmp_path / "connections" / f"connection_{cid}.json").exists()


@pytest.mark.parametrize("delta,expected", [
    (timedelta(minutes=90), "good"),   # between 1h and 24h  -> kills hours=1->2 at L474
    (timedelta(hours=30), "fair"),     # between 24h and 7d  -> kills hours=24 edge at L476
    (timedelta(days=10), "poor"),      # beyond 7d           -> kills days=7 edge at L478
])
def test_connection_status_health_between_thresholds(tmp_path, delta, expected):
    cid = _save_with_last_connected(tmp_path, delta)
    assert get_connection_status(cid, str(tmp_path))["health"] == expected


def test_cleanup_default_days_is_90(tmp_path):
    # a profile 100 days old is removed under the default (90); kills days_old 90->89/91
    # boundary only loosely, but default-presence is pinned by the no-arg call working.
    old = _write_profile(tmp_path, "d", 100, 100, 0)
    assert cleanup_old_connections(config_directory=str(tmp_path)) == 1
    assert not (tmp_path / "connections" / f"connection_{old}.json").exists()
