"""spark_to_geopandas must not silently unify mixed CRS.

Consensus finding C6 (#1354): when crs_column held more than one distinct
CRS, spark_to_geopandas took the first non-null value and dropped the
column, placing every other row under the wrong spatial reference with no
signal. The fix rejects a mixed crs_column. These tests pin the rejection
and the single-CRS restore/override paths.
"""
import pandas as pd
import pytest

pytest.importorskip("geopandas", reason="install geopandas+shapely to exercise the bridge")
pytest.importorskip("shapely", reason="install geopandas+shapely to exercise the bridge")

from siege_utilities.databricks import dataframe_bridge as bridge


def _patch_spark_to_pandas(monkeypatch, pdf):
    monkeypatch.setattr(bridge, "spark_to_pandas", lambda *a, **k: pdf.copy())


def test_mixed_crs_column_is_rejected(monkeypatch):
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (0 0)", "POINT (1 1)"],
            "geometry_crs": ["EPSG:4326", "EPSG:3857"],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    with pytest.raises(ValueError, match="multiple distinct CRS"):
        bridge.spark_to_geopandas(object(), geometry_column="geometry")


def test_single_crs_column_is_restored(monkeypatch):
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (0 0)", "POINT (1 1)"],
            "geometry_crs": ["EPSG:4326", "EPSG:4326"],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    gdf = bridge.spark_to_geopandas(object(), geometry_column="geometry")
    assert gdf.crs is not None and gdf.crs.to_epsg() == 4326
    assert "geometry_crs" not in gdf.columns


def test_explicit_crs_overrides_single_value(monkeypatch):
    # Use a non-origin point: (0, 0) maps to (0, 0) under 4326->3857 and so
    # cannot distinguish a real reprojection from a bare relabel.
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (1 1)"],
            "geometry_crs": ["EPSG:4326"],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    gdf = bridge.spark_to_geopandas(object(), geometry_column="geometry", crs="EPSG:3857")
    assert gdf.crs.to_epsg() == 3857
    # the coordinates are reprojected, not merely relabelled: EPSG:4326 (1, 1)
    # degrees maps to ~(111319.49, 111325.14) metres in EPSG:3857. Pre-#1831
    # code relabelled without transforming and left (1, 1) -> this fails.
    point = gdf.geometry.iloc[0]
    assert point.x == pytest.approx(111319.49, abs=1.0)
    assert point.y == pytest.approx(111325.14, abs=1.0)


def test_blank_stored_crs_labels_without_transforming(monkeypatch):
    # #2012 item 1: a blank/whitespace-only stored CRS is treated as absent, so
    # ``crs`` LABELS the frame without reprojecting (the documented absent-CRS
    # policy), rather than raising GeoPandas' "naive geometries" ValueError.
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (1 1)"],
            "geometry_crs": ["   "],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    gdf = bridge.spark_to_geopandas(object(), geometry_column="geometry", crs="EPSG:3857")
    assert gdf.crs.to_epsg() == 3857
    # labelled only: coordinates stay (1, 1), they are NOT reprojected to metres.
    point = gdf.geometry.iloc[0]
    assert point.x == pytest.approx(1.0) and point.y == pytest.approx(1.0)
    assert "geometry_crs" not in gdf.columns


def test_blank_stored_crs_without_arg_is_unknown(monkeypatch):
    # Blank stored CRS and no ``crs`` argument -> CRS stays unknown (None),
    # exactly as an all-null column would.
    pdf = pd.DataFrame({"geometry": ["POINT (1 1)"], "geometry_crs": [""]})
    _patch_spark_to_pandas(monkeypatch, pdf)
    gdf = bridge.spark_to_geopandas(object(), geometry_column="geometry")
    assert gdf.crs is None
    assert "geometry_crs" not in gdf.columns


def test_blank_and_known_crs_mix_is_rejected(monkeypatch):
    # A blank (treated as unknown) row mixed with a known CRS is a null/non-null
    # mix -> rejected, not silently unified under the known value.
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (0 0)", "POINT (1 1)"],
            "geometry_crs": ["EPSG:4326", "  "],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    with pytest.raises(ValueError, match="both null and"):
        bridge.spark_to_geopandas(object(), geometry_column="geometry")


def test_out_of_range_reprojection_warns_non_finite(monkeypatch):
    # #2012 item 3: latitude 100 deg lies outside EPSG:3857's area of use, so
    # reprojecting yields an infinite y. Surface it with a RuntimeWarning
    # instead of returning an unusable geometry silently.
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (0 100)"],
            "geometry_crs": ["EPSG:4326"],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    with pytest.warns(RuntimeWarning, match="non-finite"):
        bridge.spark_to_geopandas(object(), geometry_column="geometry", crs="EPSG:3857")


def test_in_range_reprojection_does_not_warn(monkeypatch, recwarn):
    # The non-finite warning must not fire for ordinary in-domain reprojection.
    pdf = pd.DataFrame(
        {
            "geometry": ["POINT (1 1)"],
            "geometry_crs": ["EPSG:4326"],
        }
    )
    _patch_spark_to_pandas(monkeypatch, pdf)
    bridge.spark_to_geopandas(object(), geometry_column="geometry", crs="EPSG:3857")
    assert not [w for w in recwarn.list if issubclass(w.category, RuntimeWarning)]
