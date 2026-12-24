"""
Custom manager for temporal boundary models with spatial query helpers.
"""

import json

from django.contrib.gis.db import models as gis_models
from django.contrib.gis.geos import Point, GEOSGeometry
from django.contrib.gis.measure import D
from django.db import models
from django.db.models.functions import Cast

__all__ = ['BoundaryManager', 'BoundaryQuerySet']


class BoundaryQuerySet(gis_models.QuerySet):
    """
    Custom QuerySet for boundary models with spatial queries.
    """

    def for_year(self, year: int):
        """Filter boundaries by vintage year."""
        return self.filter(vintage_year=year)

    def for_state(self, state_fips: str):
        """Filter boundaries by state FIPS code."""
        return self.filter(state_fips=state_fips)

    def current(self):
        """Filter to currently-valid boundaries (valid_to is NULL)."""
        return self.filter(valid_to__isnull=True)

    def valid_on(self, date):
        """Filter to boundaries valid on a specific date."""
        return self.filter(
            models.Q(valid_from__isnull=True) | models.Q(valid_from__lte=date),
            models.Q(valid_to__isnull=True) | models.Q(valid_to__gte=date),
        )

    def containing_point(self, point: Point, srid: int = 4326):
        """
        Find boundaries containing a point.

        Args:
            point: A GEOS Point object or (lon, lat) tuple
            srid: Spatial reference ID (default: 4326 WGS 84)

        Returns:
            QuerySet filtered to boundaries containing the point
        """
        if isinstance(point, tuple):
            point = Point(point[0], point[1], srid=srid)
        return self.filter(geometry__contains=point)

    def intersecting(self, geometry: GEOSGeometry):
        """
        Find boundaries intersecting a geometry.

        Args:
            geometry: Any GEOS geometry

        Returns:
            QuerySet filtered to intersecting boundaries
        """
        return self.filter(geometry__intersects=geometry)

    def within_distance(self, point: Point, distance_meters: float):
        """
        Find boundaries within a distance of a point.

        Casts the SRID-4326 geometry column to geography for PostGIS
        ST_DWithin, so the distance is measured in meters rather than degrees.

        Args:
            point: A GEOS Point object
            distance_meters: Distance in meters

        Returns:
            QuerySet filtered to boundaries within distance
        """
        return self.alias(
            _geometry_geography=Cast(
                "geometry", gis_models.GeometryField(srid=4326, geography=True)
            )
        ).filter(_geometry_geography__dwithin=(point, D(m=distance_meters)))

    def nearest(self, point, max_distance_m=None, srid: int = 4326):
        """
        Find boundaries ordered by distance from a point (nearest first).

        Orders by geodesic distance on the geometry column. When a maximum
        distance is supplied, within_distance casts the column to geography
        for ST_DWithin so the cutoff is in meters rather than degrees.

        Args:
            point: A GEOS Point object or (lon, lat) tuple
            max_distance_m: Optional max distance in meters to filter results
            srid: Spatial reference ID for tuple input (default: 4326 WGS 84)

        Returns:
            QuerySet annotated with 'distance' and ordered nearest-first
        """
        from django.contrib.gis.db.models.functions import Distance

        if isinstance(point, tuple):
            point = Point(point[0], point[1], srid=srid)
        qs = self.annotate(distance=Distance("geometry", point)).order_by("distance")
        if max_distance_m is not None:
            qs = qs.within_distance(point, max_distance_m)
        return qs

    def with_area(self):
        """
        Annotate each boundary with its calculated area.

        Returns:
            QuerySet with 'calculated_area' annotation (square meters)
        """
        from django.contrib.gis.db.models.functions import Area

        return self.annotate(calculated_area=Area("geometry"))

    def by_land_area(self, ascending: bool = True):
        """
        Order boundaries by land area.

        Args:
            ascending: True for smallest first, False for largest first

        Returns:
            Ordered QuerySet
        """
        order = "area_land" if ascending else "-area_land"
        return self.order_by(order)

    def snapshots(self, *, dataset: str | None = None, year: int | None = None):
        """Return snapshots for this boundary selection, scoped by content type.

        Snapshots refer to GEOIDs across boundary vintages. For one boundary,
        use County.objects.filter(pk=county.pk).snapshots().
        """
        from ..models.demographics import DemographicSnapshot

        snapshots = DemographicSnapshot.objects.using(self.db).filter(
            content_type__app_label=self.model._meta.app_label,
            content_type__model=self.model._meta.model_name,
            object_id__in=self.order_by().values("geoid"),
        )
        if dataset is not None:
            snapshots = snapshots.filter(dataset=dataset)
        if year is not None:
            snapshots = snapshots.filter(year=year)
        return snapshots.order_by("-year", "-pk")

    def by_population(self, year: int = None, ascending: bool = False, dataset: str = "acs5"):
        """
        Order boundaries by population.

        Requires DemographicSnapshot records to be joined.

        Args:
            year: Census year for population data (latest available if omitted)
            ascending: True for smallest first, False for largest first
            dataset: Census dataset to select (default acs5)

        Returns:
            Ordered QuerySet (population is NULL where no matching data exists)
        """
        # This requires a subquery to DemographicSnapshot
        from django.db.models import OuterRef, Subquery
        from ..models.demographics import DemographicSnapshot

        subquery = DemographicSnapshot.objects.filter(
            content_type__app_label=self.model._meta.app_label,
            content_type__model=self.model._meta.model_name,
            object_id=OuterRef("geoid"),
            dataset=dataset,
            **({"year": year} if year is not None else {}),
        ).order_by("-year", "-pk").values("total_population")[:1]

        qs = self.annotate(population=Subquery(subquery))

        order = "population" if ascending else "-population"
        return qs.order_by(order)

    def geojson(self):
        """
        Return boundaries as a GeoJSON FeatureCollection dict.

        GeoJSON is always WGS 84 (EPSG:4326) per RFC 7946.  The global
        default CRS set via :func:`~siege_utilities.geo.crs.set_default_crs`
        does not apply here — use :func:`isochrone_to_geodataframe` or
        convert the result to a GeoDataFrame if you need reprojection.

        Returns:
            GeoJSON FeatureCollection dict (always EPSG:4326).
        """
        features = []
        for boundary in self.all():
            features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(boundary.geometry.json),
                    "properties": {
                        "geoid": getattr(boundary, "geoid", boundary.feature_id),
                        "name": boundary.name,
                        "vintage_year": boundary.vintage_year,
                        "area_land": boundary.area_land,
                        "area_water": boundary.area_water,
                    },
                }
            )
        return {"type": "FeatureCollection", "features": features}


class BoundaryManager(gis_models.Manager):
    """
    Custom manager for temporal boundary models.

    Provides convenient methods for common spatial queries.

    Example:
        >>> from siege_utilities.geo.django.models import Tract
        >>> point = Point(-122.4194, 37.7749, srid=4326)
        >>> tract = Tract.objects.containing_point(point).for_year(2020).first()
    """

    def get_queryset(self):
        return BoundaryQuerySet(self.model, using=self._db)

    def snapshots(self, *, dataset: str | None = None, year: int | None = None):
        """Return GEOID snapshots for this boundary type."""
        return self.get_queryset().snapshots(dataset=dataset, year=year)

    def by_population(self, year: int = None, ascending: bool = False, dataset: str = "acs5"):
        """Order by the selected dataset's population (latest year by default)."""
        return self.get_queryset().by_population(year, ascending, dataset)

    def for_year(self, year: int):
        """Filter boundaries by vintage year."""
        return self.get_queryset().for_year(year)

    def for_state(self, state_fips: str):
        """Filter boundaries by state FIPS code."""
        return self.get_queryset().for_state(state_fips)

    def current(self):
        """Filter to currently-valid boundaries."""
        return self.get_queryset().current()

    def valid_on(self, date):
        """Filter to boundaries valid on a specific date."""
        return self.get_queryset().valid_on(date)

    def containing_point(self, point, srid: int = 4326):
        """Find boundaries containing a point."""
        return self.get_queryset().containing_point(point, srid=srid)

    def intersecting(self, geometry):
        """Find boundaries intersecting a geometry."""
        return self.get_queryset().intersecting(geometry)

    def within_distance(self, point, distance_meters: float):
        """Find boundaries within a distance of a point."""
        return self.get_queryset().within_distance(point, distance_meters)

    def nearest(self, point, max_distance_m=None, srid: int = 4326):
        """Find boundaries ordered by distance from a point."""
        return self.get_queryset().nearest(point, max_distance_m, srid=srid)

    def get_by_geoid(self, geoid: str, year: int = None):
        """
        Get a single boundary by GEOID.

        Args:
            geoid: The full GEOID
            year: Optional vintage year (returns most recent if not specified)

        Returns:
            The boundary object

        Raises:
            DoesNotExist: If no matching boundary found
        """
        qs = self.filter(geoid=geoid)
        if year:
            qs = qs.filter(vintage_year=year)
        else:
            qs = qs.order_by("-vintage_year")
        return qs.first()

    def get_children(self, parent_geoid: str, year: int):
        """
        Get child boundaries for a parent GEOID.

        For example, get all counties in a state or all tracts in a county.

        Args:
            parent_geoid: GEOID of the parent boundary
            year: Vintage year

        Returns:
            QuerySet of child boundaries
        """
        return self.filter(geoid__startswith=parent_geoid, vintage_year=year).exclude(
            geoid=parent_geoid
        )

    def bulk_create_from_geodataframe(
        self, gdf, year: int, batch_size: int = 1000, srid: int = 4326
    ):
        """
        Bulk create boundaries from a GeoPandas GeoDataFrame.

        Args:
            gdf: GeoDataFrame with GEOID, NAME, geometry, and optionally ALAND/AWATER
            year: Vintage year for these boundaries
            batch_size: Number of records per batch
            srid: Spatial reference ID for the geometry (default: 4326 WGS 84)

        Returns:
            List of the boundary objects actually inserted. Rows whose
            ``(geoid, vintage_year)`` already existed, or that repeat a GEOID
            earlier in ``gdf``, are dropped by ``ON CONFLICT DO NOTHING`` and
            are not returned (#1539). Returned instances have no primary key.
        """
        from django.contrib.gis.geos import GEOSGeometry
        from siege_utilities.geo.crs import reproject_to_epsg

        # Reproject from the frame's real CRS to the stamped SRID instead of
        # trusting the `srid` constant (which mislabelled a differently-projected
        # source); raises if the frame has no CRS (#1627).
        gdf = reproject_to_epsg(gdf, srid)

        objects = []
        for _, row in gdf.iterrows():
            geom = GEOSGeometry(row.geometry.wkt, srid=srid)

            # Ensure MultiPolygon
            if geom.geom_type == "Polygon":
                from django.contrib.gis.geos import MultiPolygon

                geom = MultiPolygon(geom, srid=srid)

            # Build object kwargs
            kwargs = {
                "geoid": str(row.get("GEOID", row.get("geoid", ""))),
                "name": str(row.get("NAME", row.get("name", ""))),
                "geometry": geom,
                "vintage_year": year,
                "area_land": row.get("ALAND", row.get("aland", row.get("area_land"))),
                "area_water": row.get("AWATER", row.get("awater", row.get("area_water"))),
            }

            # Parse GEOID into component fields
            geoid = kwargs["geoid"]
            parsed = self.model.parse_geoid(geoid)
            kwargs.update(parsed)

            # bulk_create skips save(); derive feature_id/boundary_id/source (#1539)
            objects.append(self.model(**kwargs).prepare_for_bulk())

        # Bulk create in batches. With ignore_conflicts=True Django returns every
        # input object, so report only the GEOIDs that were absent before.
        created = []
        for i in range(0, len(objects), batch_size):
            batch = objects[i : i + batch_size]
            geoids = {obj.geoid for obj in batch}
            present = set(
                self.filter(vintage_year=year, geoid__in=geoids).values_list("geoid", flat=True)
            )
            self.bulk_create(batch, ignore_conflicts=True, batch_size=batch_size)
            inserted = set(
                self.filter(vintage_year=year, geoid__in=geoids).values_list("geoid", flat=True)
            ) - present
            for obj in batch:
                if obj.geoid in inserted:
                    created.append(obj)
                    inserted.discard(obj.geoid)  # first occurrence wins in the INSERT

        return created
