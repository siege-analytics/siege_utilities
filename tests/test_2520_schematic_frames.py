"""Real coverage for the schematic-frame layer (#2520).

``siege_utilities.reporting.schematic_frames`` is pure, matplotlib-free
geometry: named-polygon frames for the schematic choropleth geom. These
symbols were flagged uncovered/undocumented by
``scripts/check_symbol_test_coverage.py`` -- BUILTIN_FRAME_BUILDERS, Region,
FrameSpec, polygon_frame, shelf_frame, grid_frame, planogram_frame. Because the
layer is backend-free, the real builders can be exercised and their geometry
asserted with no plotting dependency.
"""
import math

import pytest

from siege_utilities.reporting.schematic_frames import (
    BUILTIN_FRAME_BUILDERS,
    FrameSpec,
    Region,
    grid_frame,
    planogram_frame,
    polygon_frame,
    shelf_frame,
)

_UNIT_SQUARE = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))


class TestRegion:
    def test_centroid_anchor_defaults_to_polygon_centroid(self):
        r = Region(name="a", vertices=_UNIT_SQUARE)
        ax, ay = r.anchor
        assert math.isclose(ax, 0.5)
        assert math.isclose(ay, 0.5)

    def test_explicit_label_anchor_is_coerced_to_floats(self):
        r = Region(name="a", vertices=_UNIT_SQUARE, label_anchor=(2, 3))
        assert r.anchor == (2.0, 3.0)
        assert all(isinstance(c, float) for c in r.anchor)

    def test_empty_name_raises(self):
        with pytest.raises(ValueError, match="region name must be non-empty"):
            Region(name="", vertices=_UNIT_SQUARE)

    def test_too_few_vertices_raises(self):
        with pytest.raises(ValueError, match="at least three vertices"):
            Region(name="a", vertices=((0.0, 0.0), (1.0, 1.0)))

    def test_non_pair_vertex_raises(self):
        with pytest.raises(ValueError, match="must be an .x, y. pair"):
            Region(name="a", vertices=((0, 0), (1, 0), (1, 1, 9)))

    def test_negative_weight_raises(self):
        with pytest.raises(ValueError, match="weight must be non-negative"):
            Region(name="a", vertices=_UNIT_SQUARE, weight=-1.0)


class TestFrameSpec:
    def test_region_names_and_bounds(self):
        spec = FrameSpec(
            name="f",
            regions=(
                Region(name="a", vertices=((0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 1.0))),
                Region(name="b", vertices=((2.0, 0.0), (5.0, 0.0), (5.0, 3.0), (2.0, 3.0))),
            ),
        )
        assert spec.region_names() == ("a", "b")
        assert spec.bounds() == (0.0, 0.0, 5.0, 3.0)

    def test_empty_regions_raises(self):
        with pytest.raises(ValueError, match="at least one region"):
            FrameSpec(name="f", regions=())

    def test_duplicate_region_names_raise(self):
        with pytest.raises(ValueError, match="names must be unique; duplicates: ..a.."):
            FrameSpec(
                name="f",
                regions=(
                    Region(name="a", vertices=_UNIT_SQUARE),
                    Region(name="a", vertices=_UNIT_SQUARE),
                ),
            )


class TestPolygonFrame:
    def test_from_mapping(self):
        spec = polygon_frame({"left": _UNIT_SQUARE}, name="custom")
        assert spec.name == "custom"
        assert spec.region_names() == ("left",)

    def test_from_region_sequence(self):
        regions = [Region(name="z", vertices=_UNIT_SQUARE)]
        spec = polygon_frame(regions)
        assert spec.region_names() == ("z",)
        assert spec.name == "custom"


class TestShelfFrame:
    def test_full_unit_width_and_top_row_first(self):
        spec = shelf_frame([["a", "b"], ["c"]], gap=0.0)
        # Two rows -> y spans [0, 2]; the top (first) row sits at y in [1, 2].
        assert spec.bounds() == (0.0, 0.0, 1.0, 2.0)
        by_name = {r.name: r for r in spec.regions}
        # top row cell "a": ymin == 1.0
        assert min(y for _, y in by_name["a"].vertices) == 1.0
        # bottom row cell "c": ymin == 0.0 and spans the full width
        assert min(y for _, y in by_name["c"].vertices) == 0.0
        assert min(x for x, _ in by_name["c"].vertices) == 0.0
        assert max(x for x, _ in by_name["c"].vertices) == 1.0

    def test_weighted_cells_are_proportional(self):
        spec = shelf_frame([[("a", 3.0), ("b", 1.0)]], gap=0.0)
        by_name = {r.name: r for r in spec.regions}
        width_a = max(x for x, _ in by_name["a"].vertices) - min(x for x, _ in by_name["a"].vertices)
        width_b = max(x for x, _ in by_name["b"].vertices) - min(x for x, _ in by_name["b"].vertices)
        assert math.isclose(width_a, 0.75)
        assert math.isclose(width_b, 0.25)
        assert by_name["a"].weight == 3.0

    def test_zero_total_weight_falls_back_to_equal_widths(self):
        spec = shelf_frame([[("a", 0.0), ("b", 0.0)]], gap=0.0)
        by_name = {r.name: r for r in spec.regions}
        width_a = max(x for x, _ in by_name["a"].vertices) - min(x for x, _ in by_name["a"].vertices)
        assert math.isclose(width_a, 0.5)

    def test_no_rows_raises(self):
        with pytest.raises(ValueError, match="at least one row"):
            shelf_frame([])

    def test_empty_row_raises(self):
        with pytest.raises(ValueError, match="row 0 has no cells"):
            shelf_frame([[]])

    def test_negative_cell_weight_raises(self):
        with pytest.raises(ValueError, match="row 0 has a negative cell weight"):
            shelf_frame([[("a", -1.0)]])


class TestGridFrame:
    def test_default_cell_names(self):
        spec = grid_frame(2, 2)
        assert set(spec.region_names()) == {"r0c0", "r0c1", "r1c0", "r1c1"}

    def test_label_based_names(self):
        spec = grid_frame(1, 2, row_labels=["R"], col_labels=["X", "Y"])
        assert set(spec.region_names()) == {"R/X", "R/Y"}

    def test_explicit_names_override(self):
        spec = grid_frame(1, 2, names=[["one", "two"]])
        assert spec.region_names() == ("one", "two")

    def test_invalid_dims_raise(self):
        with pytest.raises(ValueError, match="rows >= 1 and cols >= 1"):
            grid_frame(0, 3)

    def test_bad_names_shape_raises(self):
        with pytest.raises(ValueError, match="rows x cols nested sequence"):
            grid_frame(2, 2, names=[["only", "one", "row"]])

    def test_row_labels_length_mismatch_raises(self):
        with pytest.raises(ValueError, match="row_labels must have length"):
            grid_frame(2, 2, row_labels=["only-one"])


class TestPlanogramFrame:
    def test_pairs_width_proportional_to_facings(self):
        # planogram_frame delegates to shelf_frame with its default inter-cell
        # gap, so assert the width *ratio* (the real "proportional to facings"
        # contract) rather than an absolute width.
        spec = planogram_frame([[("coke", 3.0), ("pepsi", 1.0)]])
        assert spec.name == "planogram"
        by_name = {r.name: r for r in spec.regions}
        width_coke = max(x for x, _ in by_name["coke"].vertices) - min(x for x, _ in by_name["coke"].vertices)
        width_pepsi = max(x for x, _ in by_name["pepsi"].vertices) - min(x for x, _ in by_name["pepsi"].vertices)
        assert math.isclose(width_coke / width_pepsi, 3.0)
        assert by_name["coke"].weight == 3.0

    def test_mapping_products(self):
        spec = planogram_frame([[{"product": "coke", "facings": 2.0}, {"name": "pepsi", "facings": 2.0}]])
        assert set(spec.region_names()) == {"coke", "pepsi"}

    def test_missing_product_name_raises(self):
        with pytest.raises(ValueError, match="each planogram product needs a name"):
            planogram_frame([[{"facings": 1.0}]])


class TestBuiltinFrameBuilders:
    def test_registry_maps_names_to_the_builders(self):
        assert BUILTIN_FRAME_BUILDERS == {
            "planogram": planogram_frame,
            "grid": grid_frame,
            "shelf": shelf_frame,
        }

    def test_registry_builders_are_callable_and_build_frames(self):
        spec = BUILTIN_FRAME_BUILDERS["shelf"]([["a"]])
        assert isinstance(spec, FrameSpec)
