"""Regression tests for #1521 (Census backend).

`CensusGazetteer._uncached_lookup` previously kept only the matched point's
`Counties` (or `States`) geography, so a query that geocodes inside a named
place (e.g. "1100 Congress Ave, Austin TX") resolved to the *containing
county's* polygon ("Travis") -- a silently wrong shape. The fix resolves the
most specific matched geography: an Incorporated Place when the point falls in
one, falling back to county then state.
"""

from unittest.mock import MagicMock, patch

import pytest

from siege_utilities.geo.gazetteers.census_gazetteer import (
    CensusGazetteer,
    _TIGERWEB_PLACES,
)
from siege_utilities.geo.gazetteers.base import GazetteerResult


@pytest.fixture
def census_gaz():
    return CensusGazetteer()


def _fake_resp(payload):
    resp = MagicMock(status_code=200)
    resp.json.return_value = payload
    return resp


# An addressMatch for 1100 Congress Ave, Austin TX: the point is inside both
# the Austin incorporated place and Travis County. Faithful to the real Census
# geocoder shape (field names and FIPS codes taken from a live response).
AUSTIN_MATCH = {
    "coordinates": {"x": -97.740, "y": 30.274},
    "geographies": {
        "Incorporated Places": [{
            "BASENAME": "Austin", "NAME": "Austin city",
            "STATE": "48", "PLACE": "05000", "GEOID": "4805000",
        }],
        "Counties": [{
            "BASENAME": "Travis", "STATE": "48", "COUNTY": "453",
            "GEOID": "48453",
        }],
    },
}

AUSTIN_PLACE_FEATURE = {
    "type": "Feature",
    "properties": {"GEOID": "4805000", "NAME": "Austin city"},
    "geometry": {
        "type": "Polygon",
        "coordinates": [[[-97.9, 30.1], [-97.5, 30.1],
                         [-97.5, 30.5], [-97.9, 30.5], [-97.9, 30.1]]],
    },
}


def test_place_query_resolves_to_place_not_county(census_gaz):
    pytest.importorskip("shapely")
    geocoder = _fake_resp({"result": {"addressMatches": [AUSTIN_MATCH]}})
    tiger = _fake_resp({"features": [AUSTIN_PLACE_FEATURE]})

    with patch.object(census_gaz._session, "get") as mock_get:
        mock_get.side_effect = [geocoder, tiger]
        result = census_gaz.lookup("1100 Congress Ave, Austin TX")

    assert isinstance(result, GazetteerResult)
    # The matched place, not the containing county.
    assert result.name == "Austin"
    assert result.admin_levels.get("place_fips") == "05000"
    assert result.admin_levels.get("state_fips") == "48"
    # A county label must NOT be attached to a place result.
    assert "county_fips" not in result.admin_levels

    # The polygon came from the Places MapServer, layer 4, for the place GEOID.
    tiger_url = mock_get.call_args_list[1].args[0]
    assert tiger_url.startswith(_TIGERWEB_PLACES)
    assert "/4/query" in tiger_url
    assert "GEOID%3D%274805000%27" in tiger_url or "GEOID='4805000'" in tiger_url


def test_county_still_resolved_when_no_place(census_gaz):
    pytest.importorskip("shapely")
    # A point with no incorporated place (unincorporated area) still resolves
    # to its county -- the fall-back path is unchanged.
    match = {
        "coordinates": {"x": -86.8, "y": 33.5},
        "geographies": {
            "Counties": [{
                "BASENAME": "Jefferson", "STATE": "01", "COUNTY": "073",
                "GEOID": "01073",
            }],
        },
    }
    county_feature = {
        "type": "Feature",
        "properties": {"GEOID": "01073", "NAME": "Jefferson"},
        "geometry": {"type": "Polygon",
                     "coordinates": [[[-87, 33], [-86, 33], [-86, 34],
                                      [-87, 34], [-87, 33]]]},
    }
    geocoder = _fake_resp({"result": {"addressMatches": [match]}})
    tiger = _fake_resp({"features": [county_feature]})

    with patch.object(census_gaz._session, "get") as mock_get:
        mock_get.side_effect = [geocoder, tiger]
        result = census_gaz.lookup("somewhere in Jefferson County, AL")

    assert result.name == "Jefferson"
    assert result.admin_levels.get("county_fips") == "073"
    assert "place_fips" not in result.admin_levels
    assert "State_County" in mock_get.call_args_list[1].args[0]
