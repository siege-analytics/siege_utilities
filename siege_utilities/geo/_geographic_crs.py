"""Private CRS normalization for APIs that consume longitude/latitude."""

from numbers import Real
from typing import Any


def _check_coordinate(
    value: float, limit: int, axis: str, function: str, labelled_crs: Any = None
) -> None:
    if value < -limit or value > limit:
        if labelled_crs is not None:
            # The frame carried a CRS and was reprojected, yet a coordinate is
            # still out of geographic range -- the declared CRS does not match
            # the data (e.g. raw metres tagged EPSG:4326). Point at that, not
            # at a missing CRS (#2015).
            detail = (
                f"after reprojecting from {labelled_crs} to the geographic CRS. "
                "The input's declared CRS does not match its coordinates."
            )
        else:
            detail = (
                "with no CRS. Set the input CRS before passing projected coordinates."
            )
        raise ValueError(
            f"{function}: {axis} {value} is outside [-{limit}, {limit}] {detail}"
        )


def _validate_geographic(geometry: Any, function: str, labelled_crs: Any = None) -> None:
    """Reject out-of-range coordinates without requiring optional geo imports."""
    if hasattr(geometry, "bounds"):
        minx, miny, maxx, maxy = geometry.bounds
        for value, limit, axis in (
            (minx, 180, "longitude"), (maxx, 180, "longitude"),
            (miny, 90, "latitude"), (maxy, 90, "latitude"),
        ):
            _check_coordinate(value, limit, axis, function, labelled_crs)
        return

    geojson = geometry if isinstance(geometry, dict) else getattr(geometry, "__geo_interface__", {})
    # Unwrap GeoJSON Feature / FeatureCollection dicts, which carry their
    # coordinates under "geometry"/"features", not a top-level "coordinates"
    # key -- without this they slipped through unchecked (#2015).
    gtype = geojson.get("type")
    if gtype == "FeatureCollection":
        for feature in geojson.get("features", ()) or ():
            _validate_geographic(feature, function, labelled_crs)
        return
    if gtype == "Feature":
        _validate_geographic(geojson.get("geometry") or {}, function, labelled_crs)
        return
    pending = [geojson.get("coordinates", ())]
    while pending:
        coordinates = pending.pop()
        if len(coordinates) == 0:
            continue
        if isinstance(coordinates[0], Real):
            _check_coordinate(coordinates[0], 180, "longitude", function, labelled_crs)
            _check_coordinate(coordinates[1], 90, "latitude", function, labelled_crs)
        else:
            pending.extend(coordinates)


def _geographic_geometries(geometries: Any, crs: str, function: str) -> Any:
    """Return a geographic geometry series without changing caller data."""
    source_crs = getattr(geometries, "crs", None)
    if source_crs is not None:
        result = geometries if source_crs == crs else geometries.to_crs(crs)
        # A frame that carries a CRS was previously trusted without a range
        # check, so a frame labelled EPSG:4326 that actually held metres or
        # lon > 180 reached H3/S2 as bad coordinates (empty set / bare
        # AssertionError). Apply the same range check after reprojection (#2015).
        for geometry in result:
            _validate_geographic(geometry, function, labelled_crs=source_crs)
        return result
    for geometry in geometries:
        _validate_geographic(geometry, function)
    return geometries


def _geographic_polygon(geometry: Any, crs: str, function: str) -> Any:
    """Normalize a frame/series to its polygon union, or validate a bare shape."""
    if hasattr(geometry, "crs") and hasattr(geometry, "geometry"):
        # GeoPandas inputs already require Shapely; bare H3 GeoJSON does not.
        from shapely.ops import unary_union

        geometries = _geographic_geometries(geometry.geometry, crs, function)
        return unary_union(geometries)
    _validate_geographic(geometry, function)
    return geometry
