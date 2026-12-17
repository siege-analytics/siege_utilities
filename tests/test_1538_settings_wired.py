"""Regression tests for #1538.

1. Every key in ``conf.defaults.DEFAULTS`` is actually read through ``settings``
   by code outside ``conf/`` — the config surface no longer advertises settings
   the library silently ignores.
2. ``SIEGE_CENSUS_TIMEOUT`` governs the Census client's request timeout.
3. The Census available-year ranges are deterministic (not the wall-clock year)
   and exclude the unpublished current-calendar-year vintage.
"""

import datetime
import re
from pathlib import Path


from siege_utilities.conf import defaults as conf_defaults

_SRC = Path(__file__).resolve().parents[1] / "siege_utilities"


def _source_outside_conf() -> str:
    parts = []
    for path in _SRC.rglob("*.py"):
        rel = path.relative_to(_SRC).as_posix()
        if rel.startswith("conf/"):
            continue
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def test_every_default_setting_has_a_consumer_outside_conf():
    blob = _source_outside_conf()
    missing = []
    for key in conf_defaults.DEFAULTS:
        pat = re.compile(
            rf"settings\.{re.escape(key)}\b"
            rf"|getattr\(\s*_?settings\s*,\s*['\"]{re.escape(key)}['\"]"
        )
        if not pat.search(blob):
            missing.append(key)
    assert not missing, (
        f"DEFAULTS keys advertised but never read via settings outside conf/: {missing}"
    )


def test_census_timeout_setting_is_honoured_by_the_client(monkeypatch):
    monkeypatch.setenv("SIEGE_CENSUS_TIMEOUT", "137")
    from siege_utilities.geo.census.api import CensusAPI

    client = CensusAPI(api_key="dummy-key")
    # self.timeout is what CensusAPI passes to requests.get(url, timeout=...).
    assert client.timeout == 137


def test_census_retry_setting_is_honoured(monkeypatch):
    monkeypatch.setenv("SIEGE_CENSUS_RETRY_ATTEMPTS", "9")
    from siege_utilities.conf import settings
    assert settings.CENSUS_RETRY_ATTEMPTS == 9


def test_available_census_years_are_deterministic_and_exclude_future():
    from siege_utilities.config import census_registry as r

    current_year = datetime.datetime.now().year
    # Not tied to the wall clock: the range no longer runs up to "this year",
    # so it cannot advertise the unpublished current-calendar-year vintage.
    assert max(r.AVAILABLE_CENSUS_YEARS) < current_year
    assert max(r.ACS_AVAILABLE_YEARS) < current_year
    assert current_year not in r.AVAILABLE_CENSUS_YEARS
    # One deterministic, configurable default (the settings value).
    assert r.DEFAULT_CENSUS_YEAR == conf_defaults.DEFAULTS["CENSUS_DEFAULT_YEAR"]
