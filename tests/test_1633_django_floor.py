"""#1633: the declared Django floor must match the ORM code.

The GeoDjango models under ``siege_utilities/geo/django/models/`` use the
``CheckConstraint(condition=...)`` keyword, which was introduced in Django 5.1
(it replaced ``check=``; ``condition=`` does not exist in 4.2/5.0 and raises
``TypeError`` at model-class evaluation / import time). So every declared
``django`` lower bound in ``pyproject.toml`` must be ``>=5.1`` or higher.

This test ties the two facts together so the floor cannot silently drift back
below the code again: if any model still uses ``condition=``, no declared
Django floor may be below 5.1. It also fails if the models regress to the
deprecated ``check=`` while the floor is raised, so the direction stays
documented.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
MODELS_DIR = REPO_ROOT / "siege_utilities" / "geo" / "django" / "models"

# condition= is a Django 5.1+ CheckConstraint keyword.
CONDITION_FLOOR = Version("5.1")


def _declared_django_specifiers() -> list[tuple[str, SpecifierSet]]:
    """Every ``django`` requirement across all optional-dependency extras.

    Returns (extra_name, SpecifierSet) pairs. Only the ``django`` project is
    considered (not djangorestframework etc.).
    """
    data = tomllib.loads(PYPROJECT.read_text())
    extras = data["project"].get("optional-dependencies", {})
    found: list[tuple[str, SpecifierSet]] = []
    for extra, reqs in extras.items():
        for raw in reqs:
            try:
                req = Requirement(raw)
            except Exception:
                continue
            if req.name.lower() == "django":
                found.append((extra, req.specifier))
    return found


def _models_use_condition_kwarg() -> bool:
    pat = re.compile(r"\bcondition\s*=")
    for path in MODELS_DIR.rglob("*.py"):
        if pat.search(path.read_text()):
            return True
    return False


def test_django_floor_matches_condition_kwarg_usage():
    """If the models use ``condition=``, every Django floor must be >=5.1."""
    assert _models_use_condition_kwarg(), (
        "Precondition: the geo Django models are expected to use "
        "CheckConstraint(condition=...). If that changed, revisit this guard "
        "and the declared Django floor together."
    )

    declared = _declared_django_specifiers()
    assert declared, "Expected at least one `django` requirement in pyproject extras"

    offenders = []
    for extra, spec in declared:
        # Lowest version the specifier permits to install.
        floors = [Version(s.version) for s in spec if s.operator in (">=", "==", "~=")]
        if not floors or min(floors) < CONDITION_FLOOR:
            offenders.append(f"{extra}: django{spec}")

    assert not offenders, (
        "Django models use CheckConstraint(condition=...), which requires "
        "Django >=5.1, but these extras declare a lower/underspecified floor: "
        + "; ".join(offenders)
    )


def test_models_do_not_use_deprecated_check_kwarg():
    """The chosen direction is condition= on Django 5.1+, not legacy check=.

    A regression to ``check=`` would be import-compatible with 4.2 but is the
    deprecated spelling; keep the code on the modern kwarg so the raised floor
    stays justified.
    """
    pat = re.compile(r"CheckConstraint\([^)]*\bcheck\s*=", re.DOTALL)
    offenders = []
    for path in sorted(MODELS_DIR.rglob("*.py")):
        if pat.search(path.read_text()):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, (
        "Found deprecated CheckConstraint(check=...) in: " + ", ".join(offenders)
    )
