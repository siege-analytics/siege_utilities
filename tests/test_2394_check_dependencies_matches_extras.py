"""#2394: check_dependencies() must stay reconciled with declared extras.

The old hardcoded availability list carried distributions the library never
depended on (``pymysql`` / ``cx_oracle`` / ``pyodbc``) and omitted most real
optionals. These tests pin ``pyproject.toml`` as the single source of truth so
the table cannot drift back to phantom entries.
"""

import re
import sys
import tomllib
from pathlib import Path

import siege_utilities

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def _canonical(name: str) -> str:
    """PEP 503 canonical distribution name (lowercase, runs of ._- -> -)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_distributions() -> set[str]:
    """Every distribution declared in pyproject core + optional dependencies."""
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    project = data["project"]
    specs: list[str] = list(project.get("dependencies", []))
    for extra_specs in project.get("optional-dependencies", {}).values():
        specs.extend(extra_specs)

    declared: set[str] = set()
    for spec in specs:
        match = _NAME_RE.match(spec.strip())
        if not match:
            continue
        name = _canonical(match.group(1))
        if name == "siege-utilities":  # meta-extra self reference
            continue
        declared.add(name)
    return declared


def test_pyproject_parses_and_declares_dependencies():
    declared = _declared_distributions()
    # Sanity: a few anchors we know are declared.
    assert "pandas" in declared
    assert "matplotlib" in declared
    assert "boto3" in declared


def test_every_checked_distribution_is_declared():
    """No phantom entries: each checked distribution must be a declared dep."""
    declared = _declared_distributions()
    checked = {_canonical(d) for d in siege_utilities._CHECKED_DEPENDENCIES.values()}
    missing = sorted(checked - declared)
    assert not missing, (
        f"check_dependencies() lists distribution(s) not declared in "
        f"pyproject.toml (phantom/drift): {missing}"
    )


def test_retired_phantom_distributions_absent():
    """The three distributions the library never depended on stay gone."""
    import_names = set(siege_utilities._CHECKED_DEPENDENCIES)
    dist_names = {_canonical(d) for d in siege_utilities._CHECKED_DEPENDENCIES.values()}
    for phantom in ("pymysql", "cx_oracle", "pyodbc"):
        assert phantom not in import_names
        assert _canonical(phantom) not in dist_names


def test_check_dependencies_returns_bools_for_every_entry():
    result = siege_utilities.check_dependencies()
    assert set(result) == set(siege_utilities._CHECKED_DEPENDENCIES)
    assert all(isinstance(v, bool) for v in result.values())
    # requests/tqdm are core deps -> always importable in a working install.
    assert result["requests"] is True
    assert result["tqdm"] is True
