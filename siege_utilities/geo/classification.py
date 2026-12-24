"""
Pure-numpy choropleth classification schemes.

Provides map classification (quantiles, equal interval, natural breaks, etc.)
without geopandas or mapclassify. When mapclassify is available it is used
as the primary backend; when it is not, numpy implementations use the same
upper-inclusive bin convention: a value on an interior edge belongs to the
lower bin. Natural-break edges are class maxima in both backends.

Small natural-breaks inputs use NumPy for numerical accuracy. Otherwise:
1. **mapclassify** — PySAL's mapclassify library (when installed)
2. **numpy** — pure-numpy implementations (always available)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Union

import numpy as np
import pandas as pd

try:
    import mapclassify as _mc
    _MAPCLASSIFY_AVAILABLE = True
except ImportError:
    _MAPCLASSIFY_AVAILABLE = False

try:
    import matplotlib.colors as _mcolors
    import matplotlib.pyplot as _plt
    _MATPLOTLIB_AVAILABLE = True
except ImportError:
    _MATPLOTLIB_AVAILABLE = False

log = logging.getLogger(__name__)

__all__ = [
    "AVAILABLE_SCHEMES",
    "ClassificationResult",
    "classify_choropleth",
    "classify_series",
]

ArrayLike = Union[np.ndarray, pd.Series, list]


@dataclass
class ClassificationResult:
    """Result of a classification operation.

    Attributes:
        bins: Bin assignment per value (0 .. k-1). Non-finite inputs get -1.
        breaks: k+1 edges. Bin 0 includes both bounds; subsequent bins are
            (lower, upper]. For natural breaks, breaks[1:] are class maxima.
            If the first natural-break class contains only the minimum, its
            lower edge is the next float below that minimum to keep the edges
            distinct. Constant data retains equal lower and upper bounds.
        k: Number of classes actually produced (may be < requested if data
            has fewer unique values).
        scheme: Scheme name used.
        backend: 'mapclassify' or 'numpy'.
    """

    bins: np.ndarray
    breaks: np.ndarray
    k: int
    scheme: str
    backend: str = ""


# ---------------------------------------------------------------------------
# Pure-numpy scheme implementations
# ---------------------------------------------------------------------------

def _classify_quantiles(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    percentiles = np.linspace(0, 100, k + 1)
    breaks = np.percentile(values, percentiles)
    breaks = np.unique(breaks)
    actual_k = len(breaks) - 1
    return breaks, actual_k


def _classify_equal_interval(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    breaks = np.linspace(values.min(), values.max(), k + 1)
    return breaks, k


def _natural_break_edges(minimum: float, upper_bounds: np.ndarray) -> np.ndarray:
    """Prepend a lower edge without merging a class containing only the minimum."""
    lower = np.nextafter(minimum, -np.inf) if minimum == upper_bounds[0] else minimum
    return np.concatenate([[lower], upper_bounds])


# Bound the quadratic float64 partition on the optional-backend path.
_EXACT_JENKS_MAX_VALUES = 128


def _classify_natural_breaks(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    """Fisher-Jenks minimum-SSE contiguous partition in O(n**2 * k) time."""
    sorted_vals = np.sort(values)
    n = len(sorted_vals)
    unique_vals = np.unique(sorted_vals)
    k = min(k, len(unique_vals))

    if k == len(unique_vals):
        return _natural_break_edges(sorted_vals[0], unique_vals), k

    # ssm[i, j] is the minimum SSE for values[:i+1] in j+1 nonempty
    # classes. Impossible states remain infinite, including splits of ties.
    ssm = np.full((n, k), np.inf, dtype=np.float64)
    bp = np.zeros((n, k), dtype=np.int64)

    # Segment SSE uses Welford's running mean and M2, accumulated over the
    # segment itself. Prefix sums (s2 - s1**2 / n) cancel catastrophically for
    # a tight cluster far from the data minimum, e.g. [0, 1e9, 1e9+1, ...].
    count, mean, m2 = 0, 0.0, 0.0
    for i in range(n):
        count += 1
        delta = sorted_vals[i] - mean
        mean += delta / count
        m2 += delta * (sorted_vals[i] - mean)
        ssm[i, 0] = m2
        bp[i, 0] = 0

    for j in range(1, k):
        for i in range(j, n):
            best_cost = np.inf
            best_bp = j
            # Grow the last class backward from i: its start s runs i..j.
            count, mean, m2 = 0, 0.0, 0.0
            for s in range(i, j - 1, -1):
                count += 1
                delta = sorted_vals[s] - mean
                mean += delta / count
                m2 += delta * (sorted_vals[s] - mean)
                if sorted_vals[s - 1] == sorted_vals[s]:
                    continue
                cost = ssm[s - 1, j - 1] + m2
                # <= keeps the smallest start among equal finite costs.
                if cost < np.inf and cost <= best_cost:
                    best_cost = cost
                    best_bp = s
            ssm[i, j] = best_cost
            bp[i, j] = best_bp

    breaks_idx = [n - 1]
    kk = k - 1
    while kk > 0:
        breaks_idx.append(bp[breaks_idx[-1], kk] - 1)
        kk -= 1
    breaks_idx.reverse()

    # Backtracking gives each class's last value, including a singleton max.
    # Deduplicating first values would merge that top class with its neighbour.
    return _natural_break_edges(sorted_vals[0], sorted_vals[breaks_idx]), k


def _classify_percentiles(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    """Fixed percentile breakpoints: [0, 1, 10, 50, 90, 99, 100]."""
    pcts = [0, 1, 10, 50, 90, 99, 100]
    breaks = np.percentile(values, pcts)
    breaks = np.unique(breaks)
    actual_k = len(breaks) - 1
    return breaks, actual_k


def _classify_std_mean(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    """Standard deviation classification around the mean."""
    mean = values.mean()
    std = values.std()
    if std == 0:
        return np.array([values.min(), values.max()]), 1

    half = k // 2
    lower = [mean - i * std for i in range(half, 0, -1)]
    upper = [mean + i * std for i in range(1, half + 1)]
    breaks = np.array([values.min()] + lower + [mean] + upper + [values.max()])
    breaks = np.clip(breaks, values.min(), values.max())
    breaks = np.unique(breaks)
    actual_k = len(breaks) - 1
    return breaks, actual_k


def _classify_headtailbreaks(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    """Head/tail breaks (Jiang 2013) — recursive mean splitting."""
    breaks = [values.min()]
    remaining = values.copy()
    max_iter = min(k, 40)

    for _ in range(max_iter):
        if len(remaining) < 2:
            break
        mean = remaining.mean()
        breaks.append(mean)
        head = remaining[remaining > mean]
        if len(head) == 0 or len(head) / len(remaining) >= 0.40:
            break
        remaining = head

    breaks.append(values.max())
    breaks = np.unique(breaks)
    actual_k = len(breaks) - 1
    return breaks, actual_k


def _classify_boxplot(values: np.ndarray, k: int) -> tuple[np.ndarray, int]:
    """Box plot classification: whiskers, Q1, median, Q3."""
    q1, q2, q3 = np.percentile(values, [25, 50, 75])
    iqr = q3 - q1
    lower_whisker = max(values.min(), q1 - 1.5 * iqr)
    upper_whisker = min(values.max(), q3 + 1.5 * iqr)

    breaks = np.array([values.min(), lower_whisker, q1, q2, q3, upper_whisker, values.max()])
    breaks = np.unique(breaks)
    actual_k = len(breaks) - 1
    return breaks, actual_k


_NUMPY_SCHEMES = {
    "quantiles": _classify_quantiles,
    "equal_interval": _classify_equal_interval,
    "natural_breaks": _classify_natural_breaks,
    "fisher_jenks": _classify_natural_breaks,
    "percentiles": _classify_percentiles,
    "std_mean": _classify_std_mean,
    "headtailbreaks": _classify_headtailbreaks,
    "boxplot": _classify_boxplot,
}

AVAILABLE_SCHEMES: dict[str, str] = {
    "quantiles": "Quantiles (equal count)",
    "equal_interval": "Equal Interval",
    "natural_breaks": "Natural Breaks (Fisher-Jenks)",
    "fisher_jenks": "Fisher-Jenks (natural breaks)",
    "percentiles": "Percentiles",
    "std_mean": "Standard Deviation",
    "headtailbreaks": "Head/Tail Breaks",
    "boxplot": "Box Plot",
}


# ---------------------------------------------------------------------------
# mapclassify backend
# ---------------------------------------------------------------------------

_MC_SCHEME_MAP = {
    "quantiles": "Quantiles",
    "equal_interval": "EqualInterval",
    # "natural_breaks" is documented as Fisher-Jenks (see AVAILABLE_SCHEMES) and
    # the numpy fallback aliases the two. Use the FisherJenks classifier
    # for both -- mapclassify's "NaturalBreaks" is a k-means approximation that
    # produces suboptimal, non-aliased breaks.
    "natural_breaks": "FisherJenks",
    "fisher_jenks": "FisherJenks",
    "percentiles": "Percentiles",
    "std_mean": "StdMean",
    # "headtailbreaks" is intentionally NOT routed through mapclassify. Its
    # classifier is mapclassify.HeadTailBreaks(y) -- it takes no ``k`` argument,
    # so the shared ``cls(values, k=k)`` construction raised TypeError on every
    # call and the scheme was unusable whenever mapclassify was installed
    # (#2010). It also uses a different recursive rule than the numpy
    # implementation, so routing it here would make results depend on whether
    # mapclassify is installed. The numpy backend is the single source of truth.
    # "boxplot" is intentionally NOT routed through mapclassify either (#2010).
    # mapclassify.BoxPlot emits six fixed classes with low/high outlier bands
    # (breaks like [-3.375, Q1, Q2, Q3, 11.625]), so a value lands in a
    # different class index than the numpy whisker-based classifier -- i.e. the
    # same data gets different bins depending on whether mapclassify is
    # installed. The numpy backend is the single source of truth here too.
    "max_p": "MaxP",
}


def _classify_with_mapclassify(
    values: np.ndarray, scheme: str, k: int,
) -> ClassificationResult:
    mc_name = _MC_SCHEME_MAP.get(scheme)
    if mc_name is None:
        raise ValueError(
            f"Unknown scheme '{scheme}' for mapclassify backend. "
            f"Available: {sorted(_MC_SCHEME_MAP.keys())}"
        )

    backend = "mapclassify"
    cls = getattr(_mc, mc_name)
    if scheme == "percentiles":
        classifier = cls(values)
    else:
        classifier = cls(values, k=k)

    if scheme in ("natural_breaks", "fisher_jenks"):
        # mapclassify's FisherJenks works in float32 and can return unsorted
        # or duplicated class maxima when the data sit far from the minimum.
        # Use them only when they form k strictly increasing edges; otherwise
        # fall back to the exact float64 partition.
        upper = np.asarray(classifier.bins, dtype=float)
        if len(upper) != k or np.any(np.diff(upper) <= 0):
            breaks, _ = _classify_natural_breaks(values, k)
            backend = "numpy"
        else:
            breaks = _natural_break_edges(values.min(), upper)
    else:
        breaks = np.unique(np.concatenate([[values.min()], classifier.bins]))
    actual_k = len(breaks) - 1

    # mapclassify bins are upper-inclusive (a value <= an edge belongs to that
    # bin), so a value exactly on an interior break maps to the lower bin.
    bins = np.searchsorted(breaks[1:-1], values, side="left").astype(np.intp)

    return ClassificationResult(
        bins=bins,
        breaks=breaks,
        k=actual_k,
        scheme=scheme,
        backend=backend,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def classify_series(
    values: ArrayLike,
    scheme: str = "quantiles",
    k: int = 5,
) -> ClassificationResult:
    """Classify numeric values into k bins using the named scheme.

    Backend dispatch: mapclassify (when installed) → pure numpy.
    Natural breaks (both aliases) uses the float64 NumPy partition for up to
    128 finite values, even with mapclassify installed. Above that budget,
    mapclassify may give suboptimal breaks for offset data. Malformed edges
    still trigger the NumPy fallback, which takes O(k * n**2) time.
    Bins are upper-inclusive: a value equal to an interior break belongs to
    the lower bin. NaN and positive/negative infinity are missing (bin -1)
    and do not contribute to break calculations.

    Args:
        values: Numeric array, Series, or list.
        scheme: Classification scheme name (see AVAILABLE_SCHEMES).
        k: Number of classes. Natural breaks produces min(k, n_unique)
            nonempty classes. Some schemes (percentiles, boxplot) ignore k.

    Returns:
        ClassificationResult with bin assignments, break points, and metadata.

    Raises:
        ValueError: If scheme is unknown or no finite values are supplied.
        RuntimeError: If the mapclassify backend fails for a scheme that has
            no numpy implementation to fall back to. Schemes with a numpy
            implementation fall back to it (logged at WARNING) instead.
    """
    arr = np.asarray(values, dtype=np.float64).ravel()

    missing_mask = ~np.isfinite(arr)
    clean = arr[~missing_mask]

    if len(clean) == 0:
        raise ValueError("Cannot classify empty or all-non-finite values.")

    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")

    n_unique = len(np.unique(clean))
    if n_unique == 1:
        log.warning("All values are identical; producing single-bin classification.")
        bins_clean = np.zeros(len(clean), dtype=np.intp)
        breaks = np.array([clean[0], clean[0]])
        result_bins = np.full(len(arr), -1, dtype=np.intp)
        result_bins[~missing_mask] = bins_clean
        return ClassificationResult(
            bins=result_bins, breaks=breaks, k=1, scheme=scheme, backend="numpy",
        )

    if k > len(clean):
        log.warning(
            "k=%d exceeds data size (%d); reducing to %d.",
            k, len(clean), len(clean),
        )
        k = len(clean)

    natural_breaks = scheme in ("natural_breaks", "fisher_jenks")
    if natural_breaks:
        k = min(k, n_unique)

    exact_jenks = natural_breaks and len(clean) <= _EXACT_JENKS_MAX_VALUES
    if _MAPCLASSIFY_AVAILABLE and scheme in _MC_SCHEME_MAP and not exact_jenks:
        try:
            result = _classify_with_mapclassify(clean, scheme, k)
            full_bins = np.full(len(arr), -1, dtype=np.intp)
            full_bins[~missing_mask] = result.bins
            result.bins = full_bins
            log.info(
                "Classified %d values into %d bins (scheme=%s, backend=%s)",
                len(clean), result.k, scheme, result.backend,
            )
            return result
        except Exception as exc:
            # A mapclassify failure must not mask a working numpy backend
            # (#2010). Fall back when a numpy implementation exists for the
            # scheme; otherwise there is nothing to fall back to, so re-raise.
            if scheme not in _NUMPY_SCHEMES:
                raise RuntimeError(
                    f"mapclassify failed for scheme {scheme!r}"
                ) from exc
            log.warning(
                "mapclassify backend failed for scheme %r (%s); falling back "
                "to the numpy implementation.", scheme, exc,
            )
            # fall through to the numpy path below

    if scheme not in _NUMPY_SCHEMES:
        available = sorted(set(list(_NUMPY_SCHEMES.keys()) + (
            list(_MC_SCHEME_MAP.keys()) if _MAPCLASSIFY_AVAILABLE else []
        )))
        raise ValueError(
            f"Unknown classification scheme '{scheme}'. Available: {available}"
        )

    breaks, actual_k = _NUMPY_SCHEMES[scheme](clean, k)

    bins_clean = np.searchsorted(breaks[1:-1], clean, side="left").astype(np.intp)

    full_bins = np.full(len(arr), -1, dtype=np.intp)
    full_bins[~missing_mask] = bins_clean

    log.info(
        "Classified %d values into %d bins (scheme=%s, backend=numpy)",
        len(clean), actual_k, scheme,
    )

    return ClassificationResult(
        bins=full_bins,
        breaks=breaks,
        k=actual_k,
        scheme=scheme,
        backend="numpy",
    )


def classify_choropleth(
    df: pd.DataFrame,
    column: str,
    scheme: str = "quantiles",
    k: int = 5,
    cmap: str = "YlOrRd",
) -> pd.DataFrame:
    """Classify a DataFrame column and add bin/color columns.

    This is the non-GDAL entry point for choropleth classification. It
    produces the data layer (bin assignments + hex colors) that consumers
    render using their platform's native visualization.

    Args:
        df: DataFrame (or GeoDataFrame) with a numeric column.
        column: Column name to classify.
        scheme: Classification scheme name.
        k: Number of classes.
        cmap: Matplotlib colormap name for color assignment. Requires
            matplotlib; omitted columns if unavailable.

    Returns:
        Copy of df with added columns:
            _bin: int bin assignment (0..k-1, or -1 for non-finite values)
            _break_low: lower bound of the bin
            _break_high: upper bound of the bin
            _color: hex color string (if matplotlib available)

    Raises:
        ValueError: If column not in df or values are empty.
    """
    if column not in df.columns:
        raise ValueError(f"Column '{column}' not found in DataFrame.")

    result = classify_series(df[column], scheme=scheme, k=k)

    out = df.copy()
    out["_bin"] = result.bins
    out["_break_low"] = np.where(
        result.bins >= 0,
        result.breaks[np.clip(result.bins, 0, result.k - 1)],
        np.nan,
    )
    out["_break_high"] = np.where(
        result.bins >= 0,
        result.breaks[np.clip(result.bins + 1, 1, result.k)],
        np.nan,
    )

    if _MATPLOTLIB_AVAILABLE:
        colormap = _plt.get_cmap(cmap, result.k)
        colors = []
        for b in result.bins:
            if b < 0:
                colors.append("")
            else:
                rgba = colormap(b / max(result.k - 1, 1))
                colors.append(_mcolors.to_hex(rgba))
        out["_color"] = colors
    else:
        log.warning("matplotlib not available; _color column omitted.")

    return out
