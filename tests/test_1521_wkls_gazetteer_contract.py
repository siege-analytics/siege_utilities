"""WKLS gazetteer lookup contract (#1521).

``wkls`` is an optional dependency not installed in CI, so these tests do not
exercise the real sedonadb DSL. They cover the backend-independent lookup
contract instead:

- a unique case-insensitive exact name wins over substring matches, so an
  exact name that is a substring of another place ("Austin" vs "Austin
  County") can still be looked up;
- several exact matches stay ambiguous (no silent pick);
- SQL LIKE wildcards in the query are escaped before the ``%name%`` scan.
"""

from unittest.mock import patch

import pytest

from siege_utilities.geo.gazetteers import wkls_gazetteer as wk
from siege_utilities.geo.gazetteers.base import (
    GazetteerAmbiguousError,
    GazetteerResult,
)


def _row(name, *, place_id="p1", country="US", region="Texas"):
    return {
        "id": place_id,
        "name_primary": name,
        "name_en": name,
        "country": country,
        "region": region,
        "subtype": "locality",
    }


@pytest.fixture
def gaz(monkeypatch):
    # Bypass the wkls import guard so the backend can be constructed without
    # the optional dependency installed.
    monkeypatch.setattr(wk, "WKLS_AVAILABLE", True, raising=False)
    g = wk.WklsGazetteer.__new__(wk.WklsGazetteer)
    g.provider_name = "wkls"
    return g


def test_unique_exact_name_resolves_over_substring_matches(gaz):
    # "Austin" the city vs "Austin County" — the %name% scan returns both.
    rows = [_row("Austin", place_id="austin"),
            _row("Austin County", place_id="austin-county")]
    with patch.object(gaz, "_search_metadata", return_value=rows), \
         patch.object(gaz, "_row_to_result",
                      side_effect=lambda r: GazetteerResult(
                          name=r["name_primary"], canonical_path=(),
                          geometry=None, centroid=None, country=r["country"],
                          admin_levels={}, source="wkls", raw=r)):
        result = gaz.lookup("austin")  # case-insensitive
    assert result.name == "Austin"


def test_multiple_exact_matches_still_ambiguous(gaz):
    rows = [_row("Austin", place_id="tx", region="Texas"),
            _row("Austin", place_id="mn", region="Minnesota")]
    with patch.object(gaz, "_search_metadata", return_value=rows), \
         patch.object(gaz, "_row_to_candidate", side_effect=lambda r: r):
        with pytest.raises(GazetteerAmbiguousError) as ei:
            gaz.lookup("Austin")
    assert len(ei.value.candidates) == 2


def test_no_exact_match_still_ambiguous(gaz):
    # Query is a substring of several, exact of none -> ambiguous (unchanged).
    rows = [_row("Austin County"), _row("Austinville")]
    with patch.object(gaz, "_search_metadata", return_value=rows), \
         patch.object(gaz, "_row_to_candidate", side_effect=lambda r: r):
        with pytest.raises(GazetteerAmbiguousError):
            gaz.lookup("Austin")


def test_escape_like_escapes_wildcards():
    assert wk._escape_like("plain") == "plain"
    assert wk._escape_like("A_B") == "A\\_B"
    assert wk._escape_like("100%") == "100\\%"
    assert wk._escape_like("a\\b") == "a\\\\b"


def test_search_metadata_escapes_wildcards_in_pattern(monkeypatch):
    """The %name% pattern must carry escaped wildcards, not raw ones."""
    captured = {}

    class _FakeDF:
        def __getitem__(self, key):
            captured["pattern"] = key
            return self

        def to_arrow_table(self):
            class _Arrow:
                schema = []

                def to_batches(self_inner):
                    return []
            return _Arrow()

    monkeypatch.setattr(wk, "wkls", _FakeDF(), raising=False)
    g = wk.WklsGazetteer.__new__(wk.WklsGazetteer)
    g.provider_name = "wkls"
    g._search_metadata("A_B%", country_hint=None, admin_hint=None, limit=10)
    assert captured["pattern"] == "%A\\_B\\%%"
