"""Regression tests for package consumption through alternate import roots."""

from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_extras_coherence.py"
SPEC = importlib.util.spec_from_file_location("validate_extras_coherence", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
EXTRAS_CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXTRAS_CHECKER)


def test_google_auth_is_consumed_by_google_oauth2_only_import():
    violations = EXTRAS_CHECKER.check_consumer_present(
        {"analytics": ["google-auth>=2"]},
        {"google.oauth2.credentials"},
        allowed={},
    )

    assert violations == []
