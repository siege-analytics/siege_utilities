"""Guard: a test must not fake the shared ``time.sleep`` (#1917).

``monkeypatch.setattr`` / ``unittest.mock.patch`` on a dotted
``"<module>.time.sleep"`` target (or a bare ``"time.sleep"``, or the object
form ``setattr(<module>.time, "sleep", ...)``) all resolve ``<module>.time`` to
the *shared* ``time`` module and replace its ``sleep`` for the whole process
and every thread for the duration of the test. Any other thread that waits on
``time.sleep`` then stops waiting, and its sleeps can be recorded by the test's
fake (#1906). The leak-free pattern is to replace only the module's *own*
``time`` binding, e.g. ``monkeypatch.setattr(mod, "time",
SimpleNamespace(sleep=fake))`` (delegating any real clock reads the module
needs), or to route the wait through an injectable clock.

This guard FAILS on any *new* occurrence. It is a shrinking debt ledger, not a
blanket skip:

* ``_SANCTIONED`` — files whose shared-``time.sleep`` patch is a deliberate,
  reviewed exception. Only ``crm_connector_factories.record_test_thread_sleeps``
  qualifies: it patches ``time.sleep`` but its replacement records/skips only
  the calling thread's sleeps and delegates every other thread to the real
  ``time.sleep`` (#1906), so it is not a functional cross-thread leak. The
  connector retry path sleeps in several modules at once (``connectors/_http``,
  ``connectors/_retry`` and each connector), which a single module-binding
  patch cannot cover, so this helper is the sanctioned tool there.

* ``_GRANDFATHERED`` — the exact file -> offending source lines that still leak
  today, enumerated site by site. #1917-b drains these with the per-module
  ``time``-binding technique and removes each entry as it is fixed, so the
  ledger shrinks to empty (leaving only ``_SANCTIONED``). A new leaky line in a
  grandfathered file still fails the guard: only the *enumerated* lines are
  tolerated, not the file as a whole.
"""

from __future__ import annotations

import collections
import pathlib
import re

TESTS_DIR = pathlib.Path(__file__).resolve().parent

# A patch target that is the STRING "time.sleep" or "<dotted>.time.sleep".
_STRING_TARGET = re.compile(r"""['"]((?:[\w.]+\.)?time\.sleep)['"]""")
# The object form: setattr(<expr>.time, "sleep", ...) / patch.object(time, "sleep").
_OBJECT_TARGET = re.compile(
    r"""(?:setattr|patch\.object)\(\s*([\w.]*\btime)\s*,\s*['"]sleep['"]"""
)

# Deliberate, reviewed exception — NOT debt. See module docstring + #1906.
_SANCTIONED = frozenset({"crm_connector_factories.py"})

# Shrinking debt ledger: file -> the exact (stripped) offending source lines
# still present today. #1917-b removes each entry as it fixes the site.
_GRANDFATHERED: dict[str, list[str]] = {
    "test_1411_geocode_match_quality.py": [
        'NOMINATIM_SLEEP = "siege_utilities.geo.providers.nominatim_batch.time.sleep"',
        'TAMU_SLEEP = "siege_utilities.geo.providers.tamu_batch.time.sleep"',
    ],
    "test_1436_crm_token_lifecycle.py": ['monkeypatch.setattr("time.sleep", Mock())'],
    "test_1438_crm_upsert_indices_timeout.py": [
        'monkeypatch.setattr("time.sleep", lambda s: None)'
    ],
    "test_1697_geocoding_logs_no_pii.py": ['with patch.object(geocoding.time, "sleep"):'],
    "test_1846_connector_bulk_auth.py": ['monkeypatch.setattr("time.sleep", Mock())'],
    "test_1846_connector_secret_redaction.py": ['monkeypatch.setattr("time.sleep", Mock())'],
    "test_1846_extra_boundaries.py": ["monkeypatch.setattr('time.sleep', Mock())"],
    "test_1846_new_adapter_boundaries.py": ["monkeypatch.setattr('time.sleep',Mock())"],
    "test_1846_r4_runtime_sinks.py": ["monkeypatch.setattr('time.sleep',Mock())"],
    "test_1846_r5_boundary_allmethods.py": ['monkeypatch.setattr("time.sleep", Mock())'],
    "test_1846_siblings.py": ["monkeypatch.setattr('time.sleep',Mock())"],
    "test_1996_census_missing_key.py": [
        'monkeypatch.setattr(census_api.time, "sleep", lambda seconds: None)',
        'monkeypatch.setattr(census_api.time, "sleep", lambda seconds: None)',
    ],
    "test_2013_census_malformed_key_redaction.py": [
        'monkeypatch.setattr(census_api.time, "sleep", lambda seconds: None)'
    ],
    "test_2095_salesforce_composite_partial_and_gaps.py": [
        'monkeypatch.setattr("time.sleep", lambda _: None)'
    ],
    "test_2228_salesforce_composite_identifier.py": [
        'monkeypatch.setattr("time.sleep", lambda _: None)'
    ],
    "test_connectors_dynamics_errors.py": ['monkeypatch.setattr("time.sleep", lambda _: None)'],
    "test_connectors_hubspot_errors.py": ['monkeypatch.setattr("time.sleep", lambda _: None)'],
    "test_connectors_salesforce_errors.py": ['monkeypatch.setattr("time.sleep", lambda _: None)'],
    "test_connectors_zoho_errors.py": ['monkeypatch.setattr("time.sleep", lambda _: None)'],
    "test_crm_short_credential_and_result_redaction.py": [
        "monkeypatch.setattr('time.sleep',Mock())"
    ],
    "test_instagram_token_exchange_logging.py": [
        'monkeypatch.setattr(instagram.time, "sleep", Mock())'
    ],
    "test_vista_social_connector.py": ['monkeypatch.setattr(mod.time, "sleep", lambda *_: None)'],
    "test_x_budget_enforced_per_attempt.py": [
        'monkeypatch.setattr(x_twitter.time, "sleep", lambda seconds: None)'
    ],
}


def _offending_lines_by_file() -> dict[str, list[str]]:
    """Map each test file to the stripped source lines that patch time.sleep.

    Skips this guard (it quotes the forbidden patterns) and the sanctioned
    helper. Comment lines are ignored.
    """
    offenders: dict[str, list[str]] = {}
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path.name == pathlib.Path(__file__).name or path.name in _SANCTIONED:
            continue
        hits: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if _STRING_TARGET.search(line) or _OBJECT_TARGET.search(line):
                hits.append(stripped)
        if hits:
            offenders[path.name] = hits
    return offenders


def test_no_new_test_patches_the_shared_time_sleep() -> None:
    offenders = _offending_lines_by_file()
    new: dict[str, list[str]] = {}
    for name, lines in offenders.items():
        allowed = collections.Counter(_GRANDFATHERED.get(name, []))
        extra = collections.Counter(lines) - allowed
        if extra:
            new[name] = sorted(extra.elements())
    assert not new, (
        "These test files patch the SHARED time.sleep (breaks other threads "
        "process-wide, #1917). Replace only the module's own `time` binding, "
        "e.g. monkeypatch.setattr(mod, 'time', SimpleNamespace(sleep=fake)), or "
        "route the wait through an injectable clock. New (non-grandfathered) "
        f"sites: {new}"
    )


def test_grandfather_ledger_has_no_stale_entries() -> None:
    """Keep the ledger shrinking: #1917-b must delete each entry as it is fixed.

    This also proves the guard is not vacuous — every grandfathered line must
    still be matched by the detector, so a broken (match-nothing) regex fails
    here instead of silently passing.
    """
    offenders = _offending_lines_by_file()
    stale: dict[str, list[str]] = {}
    for name, lines in _GRANDFATHERED.items():
        present = collections.Counter(offenders.get(name, []))
        missing = collections.Counter(lines) - present
        if missing:
            stale[name] = sorted(missing.elements())
    assert not stale, (
        "These grandfathered lines no longer patch the shared time.sleep — "
        "remove them from _GRANDFATHERED so the #1917 ledger keeps shrinking "
        f"(a fixed site must leave the ledger): {stale}"
    )


def test_sanctioned_exemption_is_real_not_a_dead_entry() -> None:
    """The one sanctioned exemption must actually still patch time.sleep.

    If the helper is refactored away, drop it from ``_SANCTIONED`` rather than
    carry a dead exemption that would silently absorb a future real leak.
    """
    for name in _SANCTIONED:
        path = TESTS_DIR / name
        assert path.is_file(), f"sanctioned file missing: {name}"
        text = path.read_text(encoding="utf-8")
        hit = any(
            _STRING_TARGET.search(line) or _OBJECT_TARGET.search(line)
            for line in text.splitlines()
            if not line.strip().startswith("#")
        )
        assert hit, (
            f"{name} is in _SANCTIONED but no longer patches time.sleep; "
            "remove it from _SANCTIONED (#1917)."
        )
