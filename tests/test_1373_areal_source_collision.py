"""#1373 residual: a requested variable whose name collides with a source
boundary attribute must survive the areal-interpolation source merge.

Pre-existing edge case surfaced by the #1369 hostile review and deferred from
batch 1: TIGER source boundaries carry attributes such as ``NAME``/``ALAND``/
``AWATER``; when a caller asks to interpolate a variable of the same name, the
naive ``source_boundaries.merge(df)`` auto-suffixes both to ``<name>_x`` /
``<name>_y``, so the bare name vanishes from the merged frame and
``interpolate_areal`` raises ``Variables not found in source`` -- the requested
variable is silently suffixed away.
"""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import box

from siege_utilities.geo.timeseries.longitudinal_data import (
    _merge_data_onto_source_boundaries,
)


def _source_boundaries():
    # Two adjacent unit squares with TIGER-style attributes, one of which
    # (``ALAND``) shadows a requested variable below.
    return gpd.GeoDataFrame(
        {
            "GEOID": ["01", "02"],
            "NAME": ["A", "B"],
            "ALAND": [111, 222],  # boundary land-area attribute
            "geometry": [box(0, 0, 1, 1), box(1, 0, 2, 1)],
        },
        crs="EPSG:4326",
    )


def test_merge_keeps_requested_variable_that_shadows_boundary_attr():
    df = pd.DataFrame({
        "GEOID": ["01", "02"],
        "ALAND": [10.0, 20.0],       # requested variable, same name as a boundary col
        "population": [100.0, 200.0],
    })

    merged = _merge_data_onto_source_boundaries(_source_boundaries(), df, "GEOID")

    # The requested variable keeps its bare name and its df values -- not the
    # boundary's 111/222, and not suffixed into ALAND_x/ALAND_y.
    assert "ALAND" in merged.columns
    assert "ALAND_x" not in merged.columns and "ALAND_y" not in merged.columns
    assert merged.sort_values("GEOID")["ALAND"].tolist() == [10.0, 20.0]
    # Join key, geometry and non-colliding boundary attributes are preserved.
    assert "GEOID" in merged.columns
    assert merged.geometry.name in merged.columns
    assert "NAME" in merged.columns
    assert "population" in merged.columns


def test_merge_leaves_non_colliding_frames_unchanged():
    df = pd.DataFrame({"GEOID": ["01", "02"], "population": [100.0, 200.0]})

    merged = _merge_data_onto_source_boundaries(_source_boundaries(), df, "GEOID")

    # No collision -> every boundary attribute survives alongside the data.
    for col in ("GEOID", "NAME", "ALAND", "population"):
        assert col in merged.columns
    assert merged.sort_values("GEOID")["ALAND"].tolist() == [111, 222]


def test_collided_variable_interpolates_end_to_end():
    # The merged frame must feed interpolate_areal without the
    # "Variables not found in source" raise that the naive merge produced.
    from siege_utilities.geo.interpolation.areal import interpolate_areal

    df = pd.DataFrame({
        "GEOID": ["01", "02"],
        "ALAND": [10.0, 20.0],
    })
    source_gdf = _merge_data_onto_source_boundaries(_source_boundaries(), df, "GEOID")
    # A single target square covering the right half of each source square.
    target = gpd.GeoDataFrame(
        {"GEOID": ["T"], "geometry": [box(0.5, 0, 1.5, 1)]},
        crs="EPSG:4326",
    )

    result = interpolate_areal(
        source_gdf=source_gdf,
        target_gdf=target,
        extensive_variables=["ALAND"],
        area_crs="EPSG:3857",
    )

    assert "ALAND" in result.data.columns
    value = float(result.data["ALAND"].iloc[0])
    # The requested variable interpolated from the DATA values (10.0, 20.0),
    # not the boundary attribute (111, 222): the target overlaps both sources,
    # and with the default allocate_total the sole target receives each source's
    # full value (10 + 20 = 30). The contract under test is that the variable
    # survived the merge and produced a finite, data-derived value -- before the
    # #1373 fix this raised "Variables not found in source".
    assert value == pytest.approx(30.0, rel=0.05)
