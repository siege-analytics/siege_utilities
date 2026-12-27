"""Guard-detection tests for the #1176 lazy-categorization ratchet.

`scripts/check_lazy_categorization.py` fails when a NEW lazy symbol lands
without a public/internal decision (not in `__all__`, not in
`public_api_overrides.toml`, not in the pending-decision baseline), and when a
baseline entry goes stale. These tests prove the guard actually detects both
directions — a ratchet that cannot go red is theatre.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_lazy_categorization.py"


def _load_guard():
    spec = importlib.util.spec_from_file_location("_check_lazy_categorization", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load_guard()


# --- the real tree holds the ratchet (day-one green) ---

def test_real_tree_is_clean():
    assert guard.main([]) == 0, "the ratchet must hold on the committed tree"


def test_baseline_entries_are_all_genuinely_uncovered():
    """Every pinned baseline symbol must be a real, currently-uncategorized lazy
    symbol — no phantom entries, and none already promoted/overridden."""
    import siege_utilities

    lazy = set(siege_utilities._LAZY_IMPORTS)
    all_names = set(siege_utilities.__all__)
    decided = guard.override_keys()
    uncovered = guard.uncovered_symbols(lazy, all_names, decided)
    allow = guard.allowlist_keys()

    assert allow, "baseline should not be empty while categorization is in progress"
    assert allow <= uncovered, (
        f"baseline lists symbols that are not uncategorized lazy names: "
        f"{sorted(allow - uncovered)}"
    )


# --- tamper: a NEW uncategorized lazy symbol must red the guard ---

def test_new_uncategorized_symbol_is_unlisted():
    uncovered = {"BrandNewLazyThing"}
    allow: set[str] = set()
    unlisted, stale = guard.evaluate(uncovered, allow)
    assert unlisted == ["BrandNewLazyThing"]
    assert stale == []


def test_covering_the_new_symbol_clears_it():
    # Covered either by a baseline pin or by promotion/override (which removes it
    # from `uncovered` upstream); both resolve to a clean evaluation.
    assert guard.evaluate({"BrandNewLazyThing"}, {"BrandNewLazyThing"}) == ([], [])
    assert guard.evaluate(set(), set()) == ([], [])


def test_promotion_removes_symbol_from_uncovered():
    """A symbol in __all__ or in overrides is not uncovered — the real upstream
    path by which a categorized symbol leaves the ratchet."""
    lazy = {"Foo", "Bar"}
    assert guard.uncovered_symbols(lazy, {"Foo"}, set()) == {"Bar"}
    assert guard.uncovered_symbols(lazy, set(), {"Bar"}) == {"Foo"}
    assert guard.uncovered_symbols(lazy, {"Foo"}, {"Bar"}) == set()


# --- tamper: a stale baseline entry must red the guard ---

def test_stale_baseline_entry_is_flagged():
    # 'Decided' was categorized since it was pinned, so it is no longer uncovered.
    uncovered = {"StillPending"}
    allow = {"StillPending", "Decided"}
    unlisted, stale = guard.evaluate(uncovered, allow)
    assert unlisted == []
    assert stale == ["Decided"]


def test_guard_returns_nonzero_on_unlisted_or_stale(monkeypatch, capsys):
    """main() must exit non-zero when the real evaluation finds trouble."""
    import siege_utilities

    # Inject a fake lazy symbol with no decision and not in the baseline.
    monkeypatch.setitem(siege_utilities._LAZY_IMPORTS, "__guard_probe_symbol__", (".x", "y", []))
    try:
        rc = guard.main([])
    finally:
        pass
    out = capsys.readouterr().out
    assert rc == 1
    assert "__guard_probe_symbol__" in out
