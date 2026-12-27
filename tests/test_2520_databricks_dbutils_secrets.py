"""Real coverage for the Databricks dbutils/secret helpers (#2520).

``siege_utilities.databricks.session.get_dbutils`` and
``siege_utilities.databricks.secrets.get_runtime_secret`` were flagged
uncovered by the symbol-coverage scanner. Both are exercised offline: the
secret reader against an injected mock dbutils, and the dbutils resolver's
notebook-namespace and exhausted-resolution paths (the pyspark.dbutils path
needs a real Databricks runtime and is out of scope here).
"""
import sys
import types
from unittest.mock import MagicMock

import pytest

from siege_utilities.databricks.secrets import get_runtime_secret
from siege_utilities.databricks.session import get_dbutils


class TestGetRuntimeSecret:
    def test_reads_from_injected_dbutils(self):
        dbutils = MagicMock()
        dbutils.secrets.get.return_value = "s3cr3t"
        value = get_runtime_secret("myscope", "mykey", dbutils=dbutils)
        assert value == "s3cr3t"
        dbutils.secrets.get.assert_called_once_with(scope="myscope", key="mykey")

    def test_falls_back_to_get_dbutils_when_not_injected(self, monkeypatch):
        dbutils = MagicMock()
        dbutils.secrets.get.return_value = "from-default"
        import siege_utilities.databricks.secrets as secrets_mod
        monkeypatch.setattr(secrets_mod, "get_dbutils", lambda: dbutils)
        assert get_runtime_secret("sc", "k") == "from-default"
        dbutils.secrets.get.assert_called_once_with(scope="sc", key="k")


class TestGetDbutils:
    def test_returns_dbutils_from_ipython_user_namespace(self, monkeypatch):
        # pyspark.dbutils is absent locally, so resolution falls through to the
        # IPython notebook-namespace path. Inject a fake IPython that yields a
        # dbutils handle from its user namespace.
        injected = MagicMock(name="notebook-dbutils")
        fake_ipython_mod = types.ModuleType("IPython")
        fake_ipython_mod.get_ipython = lambda: types.SimpleNamespace(user_ns={"dbutils": injected})
        monkeypatch.setitem(sys.modules, "IPython", fake_ipython_mod)

        assert get_dbutils(spark=MagicMock()) is injected

    def test_raises_runtimeerror_when_nothing_resolves(self, monkeypatch):
        # No pyspark.dbutils, and an IPython whose namespace has no dbutils.
        fake_ipython_mod = types.ModuleType("IPython")
        fake_ipython_mod.get_ipython = lambda: types.SimpleNamespace(user_ns={})
        monkeypatch.setitem(sys.modules, "IPython", fake_ipython_mod)
        # Ensure pyspark.dbutils import fails deterministically.
        monkeypatch.setitem(sys.modules, "pyspark.dbutils", None)

        with pytest.raises(RuntimeError, match="Could not resolve dbutils"):
            get_dbutils(spark=MagicMock())
