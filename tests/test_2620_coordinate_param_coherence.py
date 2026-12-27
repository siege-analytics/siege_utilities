"""#2620 — coordinate column *parameters* are canonical lat_col/lon_col library-wide.

The emitter sweep (#2596) made coordinate *columns* canonical lat/lon. This is
the reader-parameter counterpart: every public function that takes a
coordinate-column parameter names it `lat_col`/`lon_col` (and `origin_lat_col`/
`dest_lat_col` for flow maps), matching the reference `DataFrameEngine.load_points`
(`lat_col: str = "lat"`). The long-form `latitude_column`/`longitude_column`
names and the `latitude`/`longitude` defaults are gone.

This is the signature-level guard-equivalent of `check_coordinate_vocab.py`
(which guards emitted columns): a future divergence — a reintroduced
`latitude_column` parameter, or a `lat_col` default drifting back to
`"latitude"` — turns these assertions RED. Pure `inspect`, no tool-version
coupling.
"""
from __future__ import annotations

import inspect

import pytest

# Parameter names that must never appear on a coordinate-taking public function.
BANNED_PARAMS = frozenset({
    "latitude_column", "longitude_column",
    "origin_latitude_column", "origin_longitude_column",
    "dest_latitude_column", "dest_longitude_column",
    "origin_lat_column", "origin_lon_column",
    "dest_lat_column", "dest_lon_column",
})

# Canonical coordinate-parameter default values.
CANONICAL_DEFAULTS = {
    "lat_col": "lat", "lon_col": "lon",
    "origin_lat_col": "origin_lat", "origin_lon_col": "origin_lon",
    "dest_lat_col": "dest_lat", "dest_lon_col": "dest_lon",
}


def _targets():
    targets = []
    # Reference: the engine coordinate loader (lat_col="lat").
    from siege_utilities.engines.dataframe_engine import DataFrameEngine
    targets.append(DataFrameEngine.load_points)
    # 3D maps (defaults must be canonical lat/lon).
    from siege_utilities.reporting import map_3d
    targets += [map_3d.ThreeDMapRenderer.create_hexagon_layer,
                map_3d.ThreeDMapRenderer.create_column_layer,
                map_3d.create_3d_hexbin, map_3d.create_3d_columns]
    # Reporting map engine mixin.
    from siege_utilities.reporting.engines.map_engine import MapChartMixin
    for name in ("create_marker_map", "create_3d_map", "create_heatmap_map",
                 "create_cluster_map", "create_flow_map"):
        targets.append(getattr(MapChartMixin, name))
    # chart_generator public wrappers.
    from siege_utilities.reporting import chart_generator as cg
    for name in ("create_marker_map", "create_flow_map", "create_heatmap",
                 "create_choropleth_map"):
        targets.append(getattr(cg, name))
    return targets


@pytest.fixture(scope="module")
def targets():
    return _targets()


def test_no_banned_coordinate_parameter_names(targets):
    offenders = []
    for fn in targets:
        params = set(inspect.signature(fn).parameters)
        bad = params & BANNED_PARAMS
        if bad:
            offenders.append(f"{fn.__module__}.{fn.__qualname__}: {sorted(bad)}")
    assert not offenders, "Non-canonical coordinate parameter names (#2620): " + "; ".join(offenders)


def test_coordinate_parameter_defaults_are_canonical(targets):
    offenders = []
    for fn in targets:
        for pname, p in inspect.signature(fn).parameters.items():
            # Only a STRING default names a default column — assert it is
            # canonical. `None` (or no default) means "caller must supply the
            # column", a valid pass-through sentinel, not a coordinate default.
            if pname in CANONICAL_DEFAULTS and isinstance(p.default, str):
                if p.default != CANONICAL_DEFAULTS[pname]:
                    offenders.append(
                        f"{fn.__module__}.{fn.__qualname__}:{pname}={p.default!r} "
                        f"(want {CANONICAL_DEFAULTS[pname]!r})")
    assert not offenders, "Non-canonical coordinate-param defaults (#2620): " + "; ".join(offenders)


def test_reference_loader_is_canonical(targets):
    # Anchor: the reference the others match.
    from siege_utilities.engines.dataframe_engine import DataFrameEngine
    sig = inspect.signature(DataFrameEngine.load_points)
    assert sig.parameters["lat_col"].default == "lat"
    assert sig.parameters["lon_col"].default == "lon"


def test_map_3d_defaults_canonical(targets):
    from siege_utilities.reporting import map_3d
    for fn in (map_3d.create_3d_hexbin, map_3d.create_3d_columns):
        sig = inspect.signature(fn)
        assert sig.parameters["lat_col"].default == "lat"
        assert sig.parameters["lon_col"].default == "lon"
