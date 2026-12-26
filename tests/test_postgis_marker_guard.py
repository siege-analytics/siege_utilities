"""Self-test for the root conftest's PostGIS routing guard (#1652 / #1680).

The guard in the repo-root ``conftest.py`` fails collection when a Django DB
test is not routed to the live PostGIS lane (``@pytest.mark.postgis``) or
marked as a deliberate non-PostGIS DB test (``@pytest.mark.local_db``). This
module exercises that guard in an isolated pytester tree so a regression that
stops classifying a DB shape turns red here.

Covered shapes (fail collection unmarked):
  A  direct ``db`` fixture request              (pre-existing)
  B  indirect ``django_db_blocker`` via a project fixture   (#1680)
  C  a ``django.test.TestCase`` subclass                    (#1680)

Shape D (env-gated live-DB via ``SIEGE_TEST_*`` selectors) is tracked
separately on #1652 and is intentionally not asserted here.
"""

import textwrap
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

ROOT_CONFTEST = (Path(__file__).resolve().parents[1] / "conftest.py").read_text(encoding="utf-8")

# Marker stanza mirroring the repo's postgis/local_db registration so the
# pytester subprocess resolves both names.
_INI = "[pytest]\nmarkers =\n    postgis: live PostGIS\n    local_db: deliberate non-PostGIS DB\n"


# --- probes that MUST fail collection when unmarked ------------------------
_FAIL_PROBES = {
    "direct_db_fixture": "def test_probe(db):\n    pass\n",
    "indirect_blocker": textwrap.dedent(
        """
        import pytest

        @pytest.fixture
        def live(django_db_blocker):
            with django_db_blocker.unblock():
                yield

        def test_probe(live):
            pass
        """
    ),
    "django_testcase": textwrap.dedent(
        """
        from django.test import TestCase

        class TestProbe(TestCase):
            def test_probe(self):
                pass
        """
    ),
}


# --- probes that MUST pass collection (exempt / not a DB contract) ---------
_PASS_PROBES = {
    # Same indirect-blocker DB contract as above, but explicitly marked as a
    # deliberate non-PostGIS DB test, so the guard must let it through.
    "indirect_blocker_local_db": textwrap.dedent(
        """
        import pytest

        pytestmark = pytest.mark.local_db

        @pytest.fixture
        def live(django_db_blocker):
            with django_db_blocker.unblock():
                yield

        def test_probe(live):
            pass
        """
    ),
    # A plain non-DB test is never a contract.
    "plain_non_db": "def test_probe():\n    assert True\n",
}


def _make_tree(pytester, monkeypatch, name, body):
    # NB: this module must not contain the literal live-lane DSN env-var name,
    # or the guard's own file-text scan would flag this self-test. The probe
    # trees below are generated and never reference it.
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    pytester.makeconftest(ROOT_CONFTEST)
    pytester.makeini(_INI)
    pytester.makepyfile(**{f"test_{name}": body})


@pytest.mark.parametrize("name", sorted(_FAIL_PROBES))
def test_unmarked_db_test_fails_collection(pytester, monkeypatch, name):
    _make_tree(pytester, monkeypatch, name, _FAIL_PROBES[name])

    result = pytester.runpytest("-m", "postgis", "--collect-only", "-p", "no:cacheprovider")

    output = result.stdout.str() + result.stderr.str()
    assert result.ret == pytest.ExitCode.USAGE_ERROR, output
    assert "require @pytest.mark.postgis" in output, output


@pytest.mark.parametrize("name", sorted(_PASS_PROBES))
def test_exempt_or_non_db_test_collects_cleanly(pytester, monkeypatch, name):
    _make_tree(pytester, monkeypatch, name, _PASS_PROBES[name])

    result = pytester.runpytest("--collect-only", "-p", "no:cacheprovider")

    output = result.stdout.str() + result.stderr.str()
    assert result.ret == pytest.ExitCode.OK, output
    assert "require @pytest.mark.postgis" not in output, output
