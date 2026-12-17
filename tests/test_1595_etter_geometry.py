"""Regression tests for #1595.

1. ``_bounded_directional_buffer`` shifted the box by 2x the buffer, so
   "N km north of X" spanned buffer..3*buffer and excluded the first buffer km.
2. ``_buffer_geometry`` buffered in degrees by max(lat_deg, lon_deg), inflating
   the N-S reach by 1/cos(lat) away from the equator (25 km -> 52 km at ~61N).
3. ``EtterFilter.from_geoquery`` defaulted missing confidence to 1.0 (fail
   open), so ``strict_mode`` accepted a result whose confidence was unknown.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("shapely")
pytest.importorskip("pyproj")

from shapely.geometry import Point  # noqa: E402

from siege_utilities.geo.providers import etter_filter as ef  # noqa: E402
from siege_utilities.geo.providers import etter_to_geometry as etg  # noqa: E402


class TestBoundedDirectionalBox:
    def test_north_box_starts_at_the_centroid_not_one_buffer_away(self):
        centroid = Point(-122.3, 47.6)
        buffer_km = 5.0
        box = etg._bounded_directional_buffer(centroid, 0, 1, buffer_km)
        minx, miny, maxx, maxy = box.bounds
        half_lat = buffer_km / etg._KM_PER_DEG_LAT
        # Southern edge is the centroid (0 km), northern edge is 2*buffer.
        assert miny == pytest.approx(47.6, abs=1e-6)
        assert maxy == pytest.approx(47.6 + 2 * half_lat, abs=1e-6)


class TestProximityBufferIsMetric:
    @pytest.mark.parametrize("lat", [0.0, 47.6, 61.2, 80.0])
    def test_ns_and_ew_reach_match_requested_km_within_1pct(self, lat):
        buffer_km = 25.0
        buffered = etg._buffer_geometry(Point(0.0, lat), buffer_km)
        minx, miny, maxx, maxy = buffered.bounds
        ns_km = (maxy - miny) / 2 * etg._KM_PER_DEG_LAT
        ew_km = (maxx - minx) / 2 * etg._km_per_deg_lon(lat)
        assert ns_km == pytest.approx(buffer_km, rel=0.01)
        assert ew_km == pytest.approx(buffer_km, rel=0.01)


class TestConfidenceDoesNotFailOpen:
    def test_missing_confidence_is_none(self):
        gq = SimpleNamespace(spatial_relation="near", reference_location="X")
        gq.overall_confidence = None
        f = ef.EtterFilter.from_geoquery("q", gq)
        assert f.confidence is None

    def test_strict_mode_rejects_unknown_confidence(self):
        upstream = MagicMock()
        upstream.parse.return_value = SimpleNamespace(
            spatial_relation="near", reference_location="X",
            buffer_config=None, overall_confidence=None,
        )
        with patch.object(ef, "ETTER_AVAILABLE", True), \
             patch.object(ef, "_UpstreamParser", return_value=upstream):
            parser = ef.EtterParser(llm=MagicMock(), strict_mode=True)
            with pytest.raises(ef.EtterLowConfidenceError):
                parser.parse("near X")

    def test_non_strict_mode_returns_unknown_confidence(self):
        upstream = MagicMock()
        upstream.parse.return_value = SimpleNamespace(
            spatial_relation="near", reference_location="X",
            buffer_config=None, overall_confidence=None,
        )
        with patch.object(ef, "ETTER_AVAILABLE", True), \
             patch.object(ef, "_UpstreamParser", return_value=upstream):
            parser = ef.EtterParser(llm=MagicMock(), strict_mode=False)
            result = parser.parse("near X")
        assert result.confidence is None


class TestRealGeoQueryContract:
    def test_from_geoquery_against_real_etter(self):
        # #1595 item 3b / #1361: exercise from_geoquery against the REAL etter
        # GeoQuery, not an invented shape. etter >= 0.12 nests the fields in
        # sub-models (SpatialRelation.relation, ReferenceLocation.name,
        # BufferConfig.distance_m, ConfidenceScore.overall); from_geoquery must
        # flatten them to the documented str/float surface.
        pytest.importorskip("etter")
        from etter.models import (
            BufferConfig,
            ConfidenceScore,
            GeoQuery,
            ReferenceLocation,
            SpatialRelation,
        )

        gq = GeoQuery(
            spatial_relation=SpatialRelation(relation="near", category="buffer"),
            reference_location=ReferenceLocation(name="Lausanne"),
            buffer_config=BufferConfig(distance_m=5000.0, buffer_from="center"),
            confidence_breakdown=ConfidenceScore(
                overall=0.9, location_confidence=0.92, relation_confidence=0.88
            ),
            original_query="5 km near Lausanne",
        )
        f = ef.EtterFilter.from_geoquery("5 km near Lausanne", gq)
        assert f.spatial_relation == "near"
        assert f.reference_location == "Lausanne"
        assert f.buffer_distance_m == 5000.0
        assert f.confidence == 0.9
