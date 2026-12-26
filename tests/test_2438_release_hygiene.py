"""#2438 release hygiene: production-status classifier and a security policy.

siege_utilities is business-critical infrastructure, so its published metadata
must not signal a beta posture, and a package shipping credential-handling and
SQL-building code must offer a private vulnerability-disclosure channel.

Tamper check: revert the classifier in pyproject.toml to
'Development Status :: 4 - Beta', or delete SECURITY.md, and the matching test
below goes RED.
"""

import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    with open(_REPO_ROOT / "pyproject.toml", "rb") as handle:
        return tomllib.load(handle)


def test_development_status_is_production_stable():
    classifiers = _pyproject()["project"]["classifiers"]
    assert "Development Status :: 5 - Production/Stable" in classifiers
    # No stale beta/alpha/pre-production status lingers alongside it.
    assert not any(
        c.startswith("Development Status")
        and c != "Development Status :: 5 - Production/Stable"
        for c in classifiers
    ), classifiers


def test_security_policy_exists_and_is_actionable():
    security = _REPO_ROOT / "SECURITY.md"
    assert security.is_file(), "SECURITY.md must exist at the repo root"
    text = security.read_text(encoding="utf-8")
    # A reachable private disclosure channel ...
    assert "security/advisories" in text or "@" in text, "no disclosure contact"
    # ... and a supported-version policy.
    assert "Supported versions" in text or "Supported Versions" in text
