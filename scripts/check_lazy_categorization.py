#!/usr/bin/env python3
"""Fail CI when a NEW lazy symbol lands without a public/internal decision (#1176).

The #1176 effort categorizes every lazily-exported name of ``siege_utilities``
(each key of its ``_LAZY_IMPORTS`` registry) into one of:

* **canonical / extension** — promoted to ``siege_utilities.__all__`` (the
  declared public contract); and/or recorded in
  ``scripts/public_api_overrides.toml`` with a reviewed justification.
* **internal** — recorded in ``public_api_overrides.toml`` under ``[internal]``.

A symbol that is in ``_LAZY_IMPORTS`` but in NEITHER ``__all__`` NOR the
overrides file is *uncategorized*. The per-subpackage promotion batches work
that backlog down over time, so a clean-slate "zero uncategorized" gate cannot
pass today. Instead this is a **ratchet**: the currently-known uncategorized
symbols are pinned in ``scripts/lazy_categorization_allowlist.json`` (the
pending-decision baseline), and the guard fails only when:

* a NEW uncategorized lazy symbol appears that is not in the baseline
  (``unlisted`` — someone added a ``_LAZY_IMPORTS`` entry without deciding its
  tier), or
* a baseline entry is no longer uncategorized or no longer a lazy symbol
  (``stale`` — a batch categorized it, so the baseline entry must be removed to
  keep the ratchet tightening).

This keeps the categorization from eroding as new lazy names accrue, without
forcing the whole remaining backlog into one diff. When the baseline reaches
zero real entries, every lazy symbol is categorized and this guard + its
baseline can be retired.

Usage::

    python scripts/check_lazy_categorization.py [--list]

Exit code 0 when the ratchet holds, 1 on any unlisted or stale symbol.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OVERRIDES_PATH = ROOT / "scripts" / "public_api_overrides.toml"
ALLOWLIST_PATH = ROOT / "scripts" / "lazy_categorization_allowlist.json"


def override_keys(path: Path = OVERRIDES_PATH) -> set[str]:
    """Names decided in public_api_overrides.toml (any tier)."""
    if not path.exists():
        return set()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    keys: set[str] = set()
    for tier in ("canonical", "extension", "internal"):
        keys.update(data.get(tier, {}).keys())
    return keys


def allowlist_keys(path: Path = ALLOWLIST_PATH) -> set[str]:
    """Pinned pending-decision symbols (ignoring ``_``-prefixed meta keys)."""
    if not path.exists():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k for k in data if not k.startswith("_")}


def uncovered_symbols(lazy_names: set[str], all_names: set[str], decided: set[str]) -> set[str]:
    """Lazy symbols that are neither in __all__ nor decided in overrides."""
    return lazy_names - all_names - decided


def evaluate(uncovered: set[str], allow: set[str]) -> tuple[list[str], list[str]]:
    """Return (unlisted, stale).

    * ``unlisted`` — uncovered symbols absent from the baseline (new, undecided).
    * ``stale`` — baseline entries that are no longer uncovered (now decided or
      no longer lazy) and must be removed.
    """
    unlisted = sorted(uncovered - allow)
    stale = sorted(allow - uncovered)
    return unlisted, stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--list", action="store_true", help="print each unlisted/stale symbol")
    args = parser.parse_args(argv)

    import siege_utilities

    lazy = set(siege_utilities._LAZY_IMPORTS)
    all_names = set(siege_utilities.__all__)
    decided = override_keys()
    allow = allowlist_keys()

    uncovered = uncovered_symbols(lazy, all_names, decided)
    unlisted, stale = evaluate(uncovered, allow)

    print(
        f"lazy symbols: {len(lazy)}; categorized (__all__ or overrides): "
        f"{len(lazy & (all_names | decided))}; uncategorized: {len(uncovered)}; "
        f"baseline: {len(allow)}; unlisted: {len(unlisted)}; stale baseline: {len(stale)}"
    )
    if args.list or unlisted or stale:
        for name in unlisted:
            print(f"  UNLISTED {name} — a new lazy symbol with no __all__/overrides decision")
        for name in stale:
            print(f"  STALE {name} — categorized or removed; delete from the baseline")
    if unlisted:
        print(
            "\nAdd each UNLISTED symbol to siege_utilities.__all__ (with a reviewed "
            "entry in scripts/public_api_overrides.toml) if it is public, or record it "
            "under [internal] in that file if it is not — then, if you are only "
            "acknowledging a pending decision, add it to the baseline.",
            file=sys.stderr,
        )
    return int(bool(unlisted or stale))


if __name__ == "__main__":
    sys.exit(main())
