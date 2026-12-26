"""Fail closed when a live Django database test is missing the PostGIS marker.

Both the generic matrix and the live service lane collect the whole test tree.
The former excludes ``postgis`` tests; the latter selects them. A new test
requesting a Django DB fixture without the marker must fail collection, not
silently run only in the wrong lane or disappear from the service lane.
"""

from functools import lru_cache

import pytest


_DB_FIXTURES = frozenset({"db", "transactional_db", "pg_dsn"})


@lru_cache(maxsize=None)
def _uses_live_postgres_dsn(path):
    """Catch directly connected tests whose skip gate uses the project's DSN."""
    return "SIEGE_UTILITIES_TEST_PG_DSN" in path.read_text(encoding="utf-8")


def _requests_blocker_via_project_fixture(item):
    """True when a *project* fixture in the item's closure requests
    ``django_db_blocker`` (#1680, shape B).

    pytest-django injects ``django_db_blocker`` into every test's fixture
    closure and its own ``db`` / ``transactional_db`` fixtures request it, so a
    bare closure membership test would flag everything. A project fixture that
    names ``django_db_blocker`` in its own signature, however, is a genuine DB
    contract even when the test requests it only indirectly. Exclude
    pytest-django's own fixtures by module so only project fixtures count.
    """
    fixtureinfo = getattr(item, "_fixtureinfo", None)
    if fixtureinfo is None:
        return False
    name2defs = fixtureinfo.name2fixturedefs
    for name in fixtureinfo.names_closure:
        if name == "django_db_blocker":
            # pytest-django's own fixture; not a project DB contract by itself.
            continue
        for fixturedef in name2defs.get(name, ()):
            if "django_db_blocker" not in fixturedef.argnames:
                continue
            module = getattr(fixturedef.func, "__module__", "") or ""
            if not module.startswith("pytest_django"):
                return True
    return False


def _is_transaction_testcase(item):
    """True when the item is a method of a Django ``TransactionTestCase``
    subclass, which includes ``TestCase`` (#1680, shape C).

    Such a class drives the live database through its own setup, so it is a DB
    contract even though it requests no DB fixture by name. Django is a hard
    dependency, but guard the import so a stripped environment degrades to the
    existing checks rather than erroring in collection.
    """
    cls = getattr(item, "cls", None)
    if not isinstance(cls, type):
        return False
    try:
        from django.test import TransactionTestCase
    except Exception:
        return False
    return issubclass(cls, TransactionTestCase)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Require explicit live-service routing for collected Django DB tests.

    A DB contract runs only in the live PostGIS lane unless it is explicitly a
    deliberate non-PostGIS DB test (``local_db``, e.g. an in-memory SQLite
    case). An unmarked contract fails collection so it can neither run against
    the wrong backend in the generic lane nor silently vanish from the service
    lane.
    """
    missing = [
        item.nodeid
        for item in items
        if (
            _DB_FIXTURES.intersection(item.fixturenames)
            # pytest-django injects django_db_blocker into *every* test's
            # fixture closure; only an explicit request is a DB contract.
            or "django_db_blocker" in item._fixtureinfo.argnames
            or item.get_closest_marker("django_db") is not None
            or _uses_live_postgres_dsn(item.path)
            or _requests_blocker_via_project_fixture(item)
            or _is_transaction_testcase(item)
        )
        and item.get_closest_marker("postgis") is None
        and item.get_closest_marker("local_db") is None
    ]
    if missing:
        raise pytest.UsageError(
            "Live DB tests require @pytest.mark.postgis and a live "
            "PostGIS lane (or @pytest.mark.local_db for a deliberate "
            "non-PostGIS DB test); unmarked tests:\n" + "\n".join(missing)
        )
