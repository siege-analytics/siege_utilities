"""Regression tests for #2019.

The S2 cell-ID helpers previously converted inputs with ``int()``, which
silently truncates a float. A float64 cannot represent most 64-bit cell IDs
exactly, so e.g. ``s2_cell_id_to_uint64(1.5)`` returned ``1`` -- a result for
the wrong cell. Every helper must instead reject non-integral inputs with
``TypeError`` (via ``operator.index``) while still accepting numpy integers.
"""

import numpy as np
import pytest

from siege_utilities.geo import s2_utils


# s2sphere.CellId.from_lat_lng(LatLng.from_degrees(39, -98)).parent(12).
KANSAS_ID = 9773697741363347456


# ---------------------------------------------------------------------------
# s2_cell_id_to_uint64 / s2_cell_id_to_int64 need no s2sphere on the int path.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [1.5, 1.0, float(KANSAS_ID), np.float64(2.0)])
def test_uint64_rejects_floats(bad):
    with pytest.raises(TypeError):
        s2_utils.s2_cell_id_to_uint64(bad)


@pytest.mark.parametrize("bad", [1.5, 1.0, np.float64(2.0)])
def test_int64_rejects_floats(bad):
    with pytest.raises(TypeError):
        s2_utils.s2_cell_id_to_int64(bad)


@pytest.mark.parametrize(
    "good", [1, KANSAS_ID, np.int64(12345), np.uint64(12345), np.int32(7)]
)
def test_uint64_accepts_integer_like(good):
    result = s2_utils.s2_cell_id_to_uint64(good)
    assert result == int(good)
    assert isinstance(result, int)


def test_uint64_1_5_does_not_truncate_to_1():
    # The exact witness from the issue: 1.5 must not come back as 1.
    with pytest.raises(TypeError):
        s2_utils.s2_cell_id_to_uint64(1.5)


# ---------------------------------------------------------------------------
# Helpers that resolve a cell via s2sphere; skip when s2sphere is absent.
# ---------------------------------------------------------------------------

_s2 = pytest.importorskip("s2sphere")

HELPER_CALLS = {
    "s2_uint64_to_cell_id": lambda v: s2_utils.s2_uint64_to_cell_id(v),
    "s2_cell_id_to_token": lambda v: s2_utils.s2_cell_id_to_token(v),
    "s2_cell_to_boundary": lambda v: s2_utils.s2_cell_to_boundary(v),
    "s2_parent": lambda v: s2_utils.s2_parent(v, 5),
    "s2_children": lambda v: s2_utils.s2_children(v),
    "s2_kring": lambda v: s2_utils.s2_kring(v, 1),
    "s2_distance": lambda v: s2_utils.s2_distance(v, v),
}


@pytest.mark.parametrize("name", list(HELPER_CALLS))
def test_helpers_reject_float(name):
    with pytest.raises(TypeError):
        HELPER_CALLS[name](float(KANSAS_ID))


@pytest.mark.parametrize("name", list(HELPER_CALLS))
def test_helpers_accept_numpy_int(name):
    # Must not raise TypeError for a valid numpy-typed cell ID.
    HELPER_CALLS[name](np.uint64(KANSAS_ID))
