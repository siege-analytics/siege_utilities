"""Regression tests for #1489.

``slug_to_geoid`` is documented as the inverse of ``geoid_to_slug`` but was not:
  1. it lowercased alphanumeric VTD/SLD codes (``0100500008A`` -> ``...a``);
  2. non-state-prefixed levels (CBSA/region/division) got a fake state prefix
     (``35620`` CBSA -> ``nm-cbsa-620``);
  3. ``cousub``/``puma``/``cbsa``/``region``/``division`` slugs could not be
     parsed back ("No geography level found").

These assert a true round-trip for every level, and the specific probes.
"""

import pytest

from siege_utilities.geo.geoid_utils import GEOID_LENGTHS, geoid_to_slug, slug_to_geoid

# One representative GEOID per level that ``geoid_to_slug`` accepts.
ROUNDTRIP_CASES = {
    "state": "06",
    "county": "06037",
    "tract": "06037101100",
    "block_group": "060371011001",
    "block": "060371011001001",
    "place": "0644000",
    "zcta": "90210",
    "cd": "0614",
    "sldu": "06001",
    "sldl": "06001",
    "vtd": "06037000123",
    "cousub": "0603791400",
    "puma": "0603700",
    "cbsa": "35620",
    "urban_area": "51445",
    "region": "4",
    "division": "4",
    "tabblock20": "060371011001001",
    "tabblock10": "060371011001001",
    "vtd20": "06037000123",
}


@pytest.mark.parametrize("level,geoid", sorted(ROUNDTRIP_CASES.items()))
def test_slug_round_trips_for_every_level(level, geoid):
    slug = geoid_to_slug(geoid, level)
    assert slug_to_geoid(slug) == geoid, f"{level}: {geoid!r} -> {slug!r} -> {slug_to_geoid(slug)!r}"


def test_every_geoid_length_level_is_covered():
    # Guard against a new level silently escaping the round-trip contract.
    missing = set(GEOID_LENGTHS) - set(ROUNDTRIP_CASES) - {"nation"}
    assert not missing, f"levels with no round-trip case: {sorted(missing)}"


def test_alphanumeric_vtd_keeps_its_case():
    # Falsifier from the issue.
    assert slug_to_geoid(geoid_to_slug("0100500008A", "vtd")) == "0100500008A"


def test_lowercased_alphanumeric_vtd_slug_resolves_to_canonical_uppercase():
    # A URL router that lower-cases the path must still resolve to the
    # canonical (upper-case) TIGER VTD GEOID.
    assert slug_to_geoid("al-005-vtd-00008a") == "0100500008A"


def test_cbsa_slug_has_no_fake_state_prefix():
    slug = geoid_to_slug("35620", "cbsa")
    # New York-Newark CBSA must not be labelled New Mexico ("nm-...").
    assert not slug.startswith("nm-")
    assert slug_to_geoid(slug) == "35620"


def test_puma_and_cousub_slugs_parse_back():
    assert slug_to_geoid(geoid_to_slug("0603700", "puma")) == "0603700"
    assert slug_to_geoid(geoid_to_slug("0603791400", "cousub")) == "0603791400"


def test_region_slug_parses_back():
    assert slug_to_geoid(geoid_to_slug("4", "region")) == "4"
