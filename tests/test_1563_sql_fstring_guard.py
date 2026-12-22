"""#1563: the class guard for unvetted SQL built by string interpolation.

Tamper tests for ``scripts/check_sql_fstring.py``:
 * guarded-thing-WRONG — a real unvetted interpolation (a column/table name
   not produced by a vetted helper) MUST be flagged;
 * guarded-thing-ABSENT — a stale allow-list entry (listed site no longer a
   violation) MUST fail, so the list cannot silently rot;
and the complements: a vetted interpolation must NOT be flagged, and the real
``siege_utilities/`` tree must pass against the committed allow-list.
"""

import ast
import importlib.util
import json
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO / "scripts" / "check_sql_fstring.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_sql_fstring", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


csf = _load()


def _violation(src: str) -> bool:
    """Parse one expression statement and test its first call arg."""
    call = ast.parse(src, mode="eval").body
    assert isinstance(call, ast.Call)
    return csf._dynamic_sql_violation(call.args[0])


# ---- guarded-thing-WRONG: unvetted interpolations are flagged ----

@pytest.mark.parametrize(
    "src",
    [
        'con.execute(f"SELECT * FROM {table}")',
        'con.execute(f"DELETE FROM {t} WHERE id = {user_id}")',
        'con.sql("SELECT * FROM " + table_name)',
        'cur.execute("SELECT * FROM %s" % table)',
    ],
)
def test_unvetted_interpolation_is_flagged(src):
    assert _violation(src) is True


# ---- complement: vetted interpolations are NOT flagged ----

@pytest.mark.parametrize(
    "src",
    [
        'con.execute(f"SELECT * FROM {validate_sql_identifier(table)}")',
        'con.execute(f"SELECT * FROM {validate_sql_identifier_in(t, df.columns)}")',
        'con.execute(f"USE DATABASE {_quote_ident(db)}")',
        'con.execute(f"INSERT INTO {_quote_object_name(tbl)} VALUES (?)")',
        'con.execute(f"SELECT * FROM t LIMIT {int(n)}")',
        'con.execute(f"SELECT * FROM {TABLE_CONSTANT}")',
        'con.execute("SELECT 1")',  # plain constant, no interpolation
    ],
)
def test_vetted_interpolation_not_flagged(src):
    assert _violation(src) is False


# ---- the guard is scoped to SQL-executing methods only ----

def test_non_sql_method_not_scanned(tmp_path):
    f = tmp_path / "m.py"
    f.write_text('def g(x):\n    return logger.info(f"ran {x}")\n')
    assert csf.scan(tmp_path) == []


def test_scan_finds_injection_in_a_file(tmp_path):
    f = tmp_path / "m.py"
    f.write_text('def g(con, table):\n    con.execute(f"SELECT * FROM {table}")\n')
    found = csf.scan(tmp_path)
    assert len(found) == 1
    assert found[0]["method"] == "execute"


# ---- guarded-thing-ABSENT: a stale allow-list entry fails ----

def test_stale_allowlist_entry_fails(tmp_path, monkeypatch, capsys):
    # A clean tree (no violations) but an allow-list naming a site that does
    # not exist must FAIL, so the list cannot keep covering a removed line.
    clean = tmp_path / "pkg"
    clean.mkdir()
    (clean / "ok.py").write_text('con.execute("SELECT 1")\n')
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"allow": {"pkg/ok.py:999:execute": "gone"}}))
    monkeypatch.setattr(csf, "_ALLOWLIST", allow)
    monkeypatch.setattr("sys.argv", ["check_sql_fstring.py", "--root", str(clean)])
    rc = csf.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "STALE" in out


def test_unlisted_violation_fails(tmp_path, monkeypatch, capsys):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "bad.py").write_text('con.execute(f"SELECT * FROM {table}")\n')
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"allow": {}}))
    monkeypatch.setattr(csf, "_ALLOWLIST", allow)
    monkeypatch.setattr("sys.argv", ["check_sql_fstring.py", "--root", str(pkg)])
    rc = csf.main()
    out = capsys.readouterr().out
    assert rc == 1
    assert "UNVETTED" in out


# ---- the real tree passes against the committed allow-list ----

def test_real_tree_passes(monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["check_sql_fstring.py", "--root", str(_REPO / "siege_utilities")],
    )
    rc = csf.main()
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "PASS" in out
