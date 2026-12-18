"""Regression tests for GeoDjango loaders stamping SRID without reprojecting (#1627).

The loaders converted GeoDataFrame rows to GEOS with a CONSTANT srid, never
consulting gdf.crs — so a differently-projected source was mislabelled (garbage
coordinates for a metres source, a silent datum mislabel for NAD83 vs WGS84).
"""

import os

import geopandas as gpd
import pytest
from shapely.geometry import box

from siege_utilities.geo.crs import reproject_to_epsg


class TestReprojectToEpsg:
    """The shared helper every loader now routes through."""

    def test_reprojects_from_real_crs_to_target(self):
        # A 3857 (metres) frame must come back as true 4326 degrees, not be
        # relabelled in place.
        frame = gpd.GeoDataFrame(
            {"id": [1]}, geometry=[box(-118.21, 33.99, -118.19, 34.01)], crs=4326
        ).to_crs(3857)
        out = reproject_to_epsg(frame, 4326)
        assert out.crs.to_epsg() == 4326
        xmin, ymin, xmax, ymax = out.total_bounds
        assert xmin == pytest.approx(-118.21, abs=1e-6)
        assert ymin == pytest.approx(33.99, abs=1e-6)
        assert xmax == pytest.approx(-118.19, abs=1e-6)
        assert ymax == pytest.approx(34.01, abs=1e-6)

    def test_no_op_when_already_target(self):
        frame = gpd.GeoDataFrame({"id": [1]}, geometry=[box(0, 0, 1, 1)], crs=4326)
        assert reproject_to_epsg(frame, 4326).total_bounds[0] == pytest.approx(0.0)

    def test_missing_crs_raises(self):
        frame = gpd.GeoDataFrame({"id": [1]}, geometry=[box(0, 0, 1, 1)])
        frame = frame.set_crs(None, allow_override=True)
        with pytest.raises(ValueError, match="no CRS"):
            reproject_to_epsg(frame, 4326)


@pytest.mark.postgis
@pytest.mark.skipif(
    os.environ.get("SIEGE_TEST_POSTGIS") != "1",
    reason="Set SIEGE_TEST_POSTGIS=1 + a PostGIS test DB; see docs/testing/postgis.md.",
)
class TestBulkCreateReprojects:
    """bulk_create_from_geodataframe must reproject, not trust the srid arg (#1627)."""

    def test_mismatched_source_crs_is_reprojected_not_mislabelled(self, db):
        from siege_utilities.geo.django.models import County

        # Frame is in 3857 (metres) but the caller takes the DEFAULT srid=4326.
        # Pre-fix: metres were stamped srid=4326 → garbage extent. Post-fix: the
        # frame is reprojected 3857→4326 so the stored extent is the true bbox.
        frame = gpd.GeoDataFrame(
            {"GEOID": ["06099"], "NAME": ["Imported"]},
            geometry=[box(-118.21, 33.99, -118.19, 34.01)], crs=4326,
        ).to_crs(3857)
        created = County.objects.bulk_create_from_geodataframe(frame, 2020)  # srid=4326 default
        assert len(created) == 1
        county = County.objects.get(geoid="06099", vintage_year=2020)
        assert county.geometry.srid == 4326
        assert county.geometry.extent == pytest.approx(
            (-118.21, 33.99, -118.19, 34.01), abs=1e-6
        )
