"""Real coverage for the stdlib-only runtime guard (#2520).

``siege_utilities.runtime.RuntimeGuardError`` and ``is_databricks_runtime``
were flagged uncovered by ``scripts/check_symbol_test_coverage.py``. The guard
is deliberately stdlib-only, so both are exercised directly with no heavy deps.
"""
from pathlib import Path

from siege_utilities.runtime import RuntimeGuardError, is_databricks_runtime


class TestRuntimeGuardError:
    def test_is_a_runtime_error_subclass(self):
        assert issubclass(RuntimeGuardError, RuntimeError)

    def test_carries_diagnostics_and_appends_remediation_to_message(self):
        err = RuntimeGuardError(
            "pydantic is broken",
            diagnostics={"pydantic_v2": False},
            remediation="pip install 'pydantic>=2'",
        )
        assert err.diagnostics == {"pydantic_v2": False}
        assert err.remediation == "pip install 'pydantic>=2'"
        text = str(err)
        assert "pydantic is broken" in text
        assert "Remediation:" in text
        assert "pip install 'pydantic>=2'" in text

    def test_defaults_are_empty_and_message_has_no_remediation_block(self):
        err = RuntimeGuardError("plain failure")
        assert err.diagnostics == {}
        assert err.remediation == ""
        assert str(err) == "plain failure"


class TestIsDatabricksRuntime:
    def test_true_when_runtime_version_env_is_set(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_RUNTIME_VERSION", "14.3.x-scala2.12")
        assert is_databricks_runtime() is True

    def test_false_when_env_unset_and_no_dbfs(self, monkeypatch):
        monkeypatch.delenv("DATABRICKS_RUNTIME_VERSION", raising=False)
        # Neutralise the /dbfs probe so a host that happens to have /dbfs
        # (or not) does not flip the result.
        real_is_dir = Path.is_dir

        def fake_is_dir(self):
            if str(self) == "/dbfs":
                return False
            return real_is_dir(self)

        monkeypatch.setattr(Path, "is_dir", fake_is_dir)
        assert is_databricks_runtime() is False

    def test_true_via_dbfs_probe_when_env_unset(self, monkeypatch):
        monkeypatch.delenv("DATABRICKS_RUNTIME_VERSION", raising=False)
        real_is_dir = Path.is_dir

        def fake_is_dir(self):
            if str(self) == "/dbfs":
                return True
            return real_is_dir(self)

        monkeypatch.setattr(Path, "is_dir", fake_is_dir)
        assert is_databricks_runtime() is True
