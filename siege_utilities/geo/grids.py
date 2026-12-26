"""Grid-agnostic dispatch wrappers over H3 and S2.

Lets consumer code call :func:`index_points` / :func:`index_polygon`
without committing to one grid system at the call site. The wrappers
infer the grid from which keyword arguments are present, with explicit
override via ``grid="h3"`` or ``grid="s2"``.

Inference rules (applied in order):

    1. If ``grid=`` is passed → that wins.
    2. Else if any S2-only kwarg is present (``max_cells``, ``min_level``,
       ``max_level``, ``level``) → S2.
    3. Else if ``resolution=`` is present → H3.
    4. Else → H3 (the more common viz path).

Mixing ``resolution=`` with S2-only kwargs in one call raises
:class:`ValueError` rather than guessing — the caller should pass
``grid=`` explicitly to disambiguate.

These wrappers exist to keep ``reporting/`` and consumer modules
backend-agnostic; they don't add functionality beyond what the underlying
``h3_utils`` / ``s2_utils`` modules already do.
"""

from __future__ import annotations

import logging
from typing import Any, Optional


log = logging.getLogger(__name__)

__all__ = [
    "Grid",
    "index_points",
    "index_polygon",
    "infer_grid",
]

#: Recognised ``grid=`` argument values. ``None`` means "infer".
Grid = Optional[str]  # Literal["h3", "s2", None] in 3.8+ — staying loose for older callers

_S2_ONLY_KWARGS = frozenset({"max_cells", "min_level", "max_level", "level"})

# Only S2 cell IDs have a signed int64 form (they can exceed signed BIGINT);
# H3 (and geohash) IDs are strings/hex with no signed representation, so
# ``as_signed`` is rejected for them rather than silently ignored (#2017).
_AS_SIGNED_NON_S2_MESSAGE = (
    "as_signed=True is only supported for the S2 grid, whose cell IDs can "
    "exceed signed BIGINT; H3/geohash cell IDs have no signed int64 form. "
    "Drop as_signed, or switch to grid='s2'."
)
_H3_ONLY_KWARGS = frozenset({"resolution"})


def infer_grid(grid: Grid, kwargs: dict) -> str:
    """Resolve ``grid=`` per the documented inference rules.

    Returns ``"h3"`` or ``"s2"``; raises :class:`ValueError` if the
    inputs contradict the chosen grid. Pure function — does not mutate
    *kwargs*.
    """
    has_s2 = any(k in kwargs and kwargs[k] is not None for k in _S2_ONLY_KWARGS)
    has_h3 = any(k in kwargs and kwargs[k] is not None for k in _H3_ONLY_KWARGS)

    if grid is not None:
        if grid not in ("h3", "s2"):
            raise ValueError(f"grid must be 'h3' or 's2' (or None), got {grid!r}")
        # Explicit grid wins, but reject foreign kwargs rather than silently
        # dropping them (a hard-to-diagnose 'why didn't max_cells take effect?'
        # bug otherwise).
        if grid == "h3" and has_s2:
            offenders = [k for k in _S2_ONLY_KWARGS if kwargs.get(k) is not None]
            raise ValueError(
                f"grid='h3' was passed alongside S2-only kwargs {offenders}. "
                "Either drop the S2 kwargs or switch to grid='s2'."
            )
        if grid == "s2" and has_h3:
            offenders = [k for k in _H3_ONLY_KWARGS if kwargs.get(k) is not None]
            raise ValueError(
                f"grid='s2' was passed alongside H3-only kwargs {offenders}. "
                "Either drop the H3 kwargs or switch to grid='h3'."
            )
        return grid

    if has_s2 and has_h3:
        raise ValueError(
            "Ambiguous: passed both H3 (resolution) and S2 (level / max_cells) "
            "kwargs in one call. Pass grid='h3' or grid='s2' explicitly."
        )
    if has_s2:
        return "s2"
    if has_h3:
        return "h3"
    return "h3"  # default: visualization-friendly


def index_points(
    df: Any,
    lat_col: str,
    lon_col: str,
    *,
    grid: Grid = None,
    resolution: Optional[int] = None,
    level: Optional[int] = None,
    engine: Any = None,
    **kwargs: Any,
) -> Any:
    """Compute a grid cell ID for each row in *df*.

    Dispatches to :func:`h3_index_points` or :func:`s2_index_points`
    based on the inference rules. Pass ``resolution=`` for H3 (default
    8) or ``level=`` for S2 (default 12). Extra keyword arguments are
    forwarded to the underlying function (e.g. ``as_token=False`` and
    ``as_signed=True`` for S2, which together return two's-complement int64
    cell IDs for a signed ``BIGINT`` store). ``as_signed`` is rejected for
    H3, which has no signed form (#2017).

    Returns:
        ``pd.Series`` of cell IDs (H3 hex strings or S2 cell tokens by
        default).
    """
    if engine is not None:
        # Engine path: hand off to the DataFrameEngine.index_points override.
        # The default on the ABC round-trips through pandas; concrete engines
        # may have native fast paths.
        return engine.index_points(
            df, lat_col, lon_col,
            grid=grid, resolution=resolution, level=level,
            **kwargs,
        )

    chosen = infer_grid(grid, {"resolution": resolution, "level": level})
    if chosen == "h3":
        # The "grid='h3' with level=" mismatch is now rejected by infer_grid,
        # so by the time we get here level is None on the H3 path.
        if "as_signed" in kwargs:
            # Clear, specific message (not the generic unexpected-kwarg one):
            # as_signed only applies to S2. Checked before importing h3_utils so
            # the contract error does not depend on the h3 extra (#2017).
            raise TypeError(_AS_SIGNED_NON_S2_MESSAGE)
        from .h3_utils import h3_index_points
        if kwargs:
            # Reject silent kwarg dropping — symmetric with the S2 path,
            # which forwards them. h3_index_points has no extra kwargs to
            # forward, so anything here is caller error.
            raise TypeError(
                f"index_points(grid='h3') got unexpected keyword argument(s): "
                f"{sorted(kwargs)}"
            )
        # resolution=0 (H3) is a valid continent-scale cell, so default only
        # when it was not supplied (`is None`), never with a falsy `or`.
        return h3_index_points(
            df, lat_col, lon_col, resolution if resolution is not None else 8
        )
    else:
        from .s2_utils import s2_index_points
        # Ditto for S2: 'resolution=' with grid='s2' is rejected by infer_grid,
        # so on the S2 path resolution is None. level=0 is a valid face cell.
        return s2_index_points(
            df, lat_col, lon_col, level if level is not None else 12, **kwargs
        )


def index_polygon(
    geometry,
    *,
    grid: Grid = None,
    resolution: Optional[int] = None,
    level: Optional[int] = None,
    max_cells: Optional[int] = None,
    min_level: Optional[int] = None,
    max_level: Optional[int] = None,
    refine: bool = True,
    as_signed: bool = False,
) -> "set | list":
    """Cover a polygon with grid cells.

    With H3: returns a :class:`set` of hex IDs at the requested
    resolution (uniform).

    With S2: if ``max_cells`` is provided (or any of ``min_level``,
    ``max_level``), returns a :class:`list` of uint64 cell IDs from
    :func:`s2_region_cover` (variable-resolution coverage with a cell-
    count budget). Otherwise returns a :class:`set` of uint64 cell IDs
    at a single ``level`` from :func:`s2_index_polygon`.

    The shape of the return value (set vs list) intentionally signals
    which mode you got. For SQL-friendly cell-id ranges, see
    :func:`s2_cells_to_ranges`.

    Raw S2 IDs can exceed signed BIGINT. Pass ``as_signed=True`` (S2 only)
    to get two's-complement int64 IDs that fit a signed ``BIGINT`` / Arrow
    ``int64`` store; it is rejected for H3, which has no signed form. Use
    ``s2_cells_to_ranges(..., as_signed=True)`` for queries against signed IDs.
    """
    kwargs_for_inference = {
        "resolution": resolution,
        "level": level,
        "max_cells": max_cells,
        "min_level": min_level,
        "max_level": max_level,
    }
    chosen = infer_grid(grid, kwargs_for_inference)

    if chosen == "h3":
        # H3 hex IDs have no signed int64 form; reject rather than ignore,
        # before importing h3_utils so the error does not need the h3 extra.
        if as_signed:
            raise TypeError(_AS_SIGNED_NON_S2_MESSAGE)
        from .h3_utils import h3_index_polygon
        # `level` is rejected by infer_grid when grid='h3'; resolution is
        # the only path here. resolution=0 is valid — default only on None.
        return h3_index_polygon(
            geometry, resolution if resolution is not None else 8
        )

    # S2 path
    from .s2_utils import s2_index_polygon, s2_region_cover
    use_region_cover = max_cells is not None or min_level is not None or max_level is not None
    if use_region_cover:
        return s2_region_cover(
            geometry,
            min_level=min_level if min_level is not None else 0,
            max_level=max_level if max_level is not None else 30,
            max_cells=max_cells if max_cells is not None else 100,
            as_signed=as_signed,
        )
    # Single-level coverage. `resolution` is rejected by infer_grid when
    # grid='s2', so only `level` reaches here. level=0 is valid — default
    # only on None.
    return s2_index_polygon(
        geometry, level if level is not None else 12, refine=refine,
        as_signed=as_signed,
    )
