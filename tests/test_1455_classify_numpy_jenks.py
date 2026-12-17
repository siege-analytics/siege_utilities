"""Numeric regression oracles for the numpy classification backend (#1455)."""

from itertools import combinations

import numpy as np
import pytest

from siege_utilities.geo import classification


def _sse(values):
    return float(np.sum((values - values.mean()) ** 2))


def _brute_force_sse(values, k):
    """Enumerate contiguous partitions without separating equal values."""
    ordered = np.sort(values)
    cuts = np.flatnonzero(np.diff(ordered)) + 1
    return min(
        sum(_sse(group) for group in np.split(ordered, split))
        for split in combinations(cuts, k - 1)
    )


def _assert_optimal(values, requested_k):
    values = np.asarray(values, dtype=float)
    expected_k = min(requested_k, len(np.unique(values)))
    result = classification.classify_series(values, "natural_breaks", requested_k)
    actual_sse = sum(_sse(values[result.bins == b]) for b in np.unique(result.bins))
    assert actual_sse == pytest.approx(_brute_force_sse(values, expected_k), abs=1e-9)
    assert result.backend == "numpy"
    assert result.k == expected_k
    np.testing.assert_array_equal(np.unique(result.bins), np.arange(expected_k))
    assert len(result.breaks) == expected_k + 1
    assert np.all(np.diff(result.breaks) > 0)
    np.testing.assert_array_equal(
        result.breaks[1:],
        [values[result.bins == b].max() for b in range(expected_k)],
    )
    return result


@pytest.mark.parametrize("n", range(6, 11))
@pytest.mark.parametrize("k", range(2, 5))
def test_numpy_jenks_matches_brute_force_random_samples(monkeypatch, n, k):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    rng = np.random.default_rng(1455 + 10 * n + k)
    for sample in range(20):
        # Exercise both distinct observations and repeated values, unsorted.
        values = rng.normal(0, 10, n) if sample % 2 else rng.integers(-4, 5, n)
        _assert_optimal(values, k)


def test_numpy_jenks_keeps_singleton_top_class(monkeypatch):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    values = [-6.85, -5.1, -4.36, -1.06, 0.58, 9.78, 13.57, 18.79]
    result = _assert_optimal(values, 4)
    np.testing.assert_array_equal(result.bins, [0, 0, 0, 1, 1, 2, 2, 3])
    np.testing.assert_array_equal(result.breaks, [-6.85, -4.36, 0.58, 13.57, 18.79])


@pytest.mark.parametrize("values", [[1, 2, 3], [3, 1, 2, 1, 3, 2]])
def test_numpy_jenks_caps_k_at_unique_count_without_empty_first_bin(monkeypatch, values):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    result = _assert_optimal(values, 5)
    np.testing.assert_array_equal(result.bins, np.asarray(values) - 1)
    assert result.breaks[0] < result.breaks[1] == 1


@pytest.mark.parametrize(
    "scheme,values,k,expected_breaks,expected_bins",
    [
        ("quantiles", [1, 2, 3, 4, 5], 2, [1, 3, 5], [0, 0, 0, 1, 1]),
        (
            "quantiles", [0, 0, 0, 0, 1, 1, 1, 2, 2, 10], 4,
            [0, 1, 1.75, 10], [0, 0, 0, 0, 0, 0, 0, 2, 2, 2],
        ),
        (
            "natural_breaks", [1, 2, 3, 100, 101, 102], 2,
            [1, 3, 102], [0, 0, 0, 1, 1, 1],
        ),
        (
            "fisher_jenks", [1, 2, 3, 100, 101, 102], 2,
            [1, 3, 102], [0, 0, 0, 1, 1, 1],
        ),
        (
            "natural_breaks", [1, 2, 3], 5,
            [np.nextafter(1.0, -np.inf), 1, 2, 3], [0, 1, 2],
        ),
        (
            "natural_breaks", [1, 1, 2, 2, 3, 3], 5,
            [np.nextafter(1.0, -np.inf), 1, 2, 3], [0, 0, 1, 1, 2, 2],
        ),
        (
            "natural_breaks", [-6.85, -5.1, -4.36, -1.06, 0.58, 9.78, 13.57, 18.79], 4,
            [-6.85, -4.36, 0.58, 13.57, 18.79], [0, 0, 0, 1, 1, 2, 2, 3],
        ),
    ],
)
def test_on_break_assignments_and_edges_agree_across_backends(
    monkeypatch, scheme, values, k, expected_breaks, expected_bins,
):
    with monkeypatch.context() as numpy_backend:
        numpy_backend.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
        result = classification.classify_series(values, scheme, k)
    np.testing.assert_array_equal(result.bins, expected_bins)
    np.testing.assert_array_equal(result.breaks, expected_breaks)

    # The numpy oracle still runs when the optional backend is absent.
    if classification._MAPCLASSIFY_AVAILABLE:
        other = classification.classify_series(values, scheme, k)
        assert other.backend == ("mapclassify" if scheme == "quantiles" else "numpy")
        assert other.k == result.k
        np.testing.assert_array_equal(other.bins, result.bins)
        np.testing.assert_array_equal(other.breaks, result.breaks)


@pytest.mark.parametrize("missing", [np.inf, -np.inf])
def test_numpy_equal_interval_treats_infinity_as_missing(monkeypatch, missing):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    result = classification.classify_series([1, 2, missing], "equal_interval", k=2)
    assert np.all(np.isfinite(result.breaks))
    np.testing.assert_array_equal(result.breaks, [1, 1.5, 2])
    np.testing.assert_array_equal(result.bins, [0, 1, -1])


@pytest.mark.parametrize("backend", [False, True], ids=["numpy", "mapclassify"])
def test_nonfinite_mask_handles_constant_and_all_missing_inputs(monkeypatch, backend):
    if backend and not classification._MAPCLASSIFY_AVAILABLE:
        pytest.skip("mapclassify is not installed")
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", backend)
    result = classification.classify_series([np.inf, 2, np.nan, 2, -np.inf])
    assert result.k == 1
    np.testing.assert_array_equal(result.breaks, [2, 2])
    np.testing.assert_array_equal(result.bins, [-1, 0, -1, 0, -1])
    with pytest.raises(ValueError, match="empty"):
        classification.classify_series([np.nan, np.inf, -np.inf])


@pytest.mark.parametrize("values,k", [
    # A tight cluster far from the minimum: prefix sums of about 3e18 cancel
    # the cluster's within-class SSE of 2.0 (exact-head review of 9b96ef2f).
    ([0, 1e9, 1e9 + 1, 1e9 + 2, 1e9 + 10], 3),
    ([1e9 + 10, 0, 1e9 + 2, 1e9, 1e9 + 1], 3),
    ([-1e12, 0, 1, 2, 10, 11], 3),
    ([0, 1e15, 1e15 + 2, 1e15 + 4, 1e15 + 64, 1e15 + 66], 3),
    ([5e8, 5e8 + 1, 5e8 + 3, 2e9, 2e9 + 1, 2e9 + 50], 4),
])
def test_numpy_jenks_is_optimal_for_clusters_far_from_minimum(monkeypatch, values, k):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    _assert_optimal(values, k)


def test_numpy_jenks_reviewer_case_finds_sse_two(monkeypatch):
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    result = _assert_optimal([0, 1e9, 1e9 + 1, 1e9 + 2, 1e9 + 10], 3)
    np.testing.assert_array_equal(result.bins, [0, 1, 1, 1, 2])


@pytest.mark.parametrize("scheme,values,k", [
    # Natural-breaks edges are class maxima, so every internal edge is a value.
    ("natural_breaks", [1, 2, 3, 10, 11, 12, 20, 21, 22], 3),
    ("equal_interval", [0, 2, 5, 7, 10], 2),
    ("quantiles", [1, 2, 3, 4, 5, 6, 7, 8], 4),
])
def test_choropleth_fallback_colours_edge_values_with_their_class(
    monkeypatch, scheme, values, k,
):
    gpd = pytest.importorskip("geopandas")
    plt = pytest.importorskip("matplotlib.pyplot")
    shapely_geometry = pytest.importorskip("shapely.geometry")
    from siege_utilities.geo import choropleth

    monkeypatch.setattr(choropleth, "HAS_MAPCLASSIFY", False)
    monkeypatch.setattr(classification, "_MAPCLASSIFY_AVAILABLE", False)
    captured = {}
    monkeypatch.setattr(
        gpd.GeoDataFrame, "plot", lambda self, **kwargs: captured.update(kwargs),
    )
    gdf = gpd.GeoDataFrame(
        {"value": values},
        geometry=[shapely_geometry.Point(i, 0) for i in range(len(values))],
    )

    fig, _ = choropleth.create_choropleth(gdf, "value", scheme=scheme, k=k)
    plt.close(fig)

    bins = classification.classify_series(gdf["value"], scheme, k).bins
    colours = plt.get_cmap("YlOrRd")(captured["norm"](np.asarray(values, dtype=float)))
    for a in range(len(values)):
        for b in range(len(values)):
            same_colour = np.array_equal(colours[a], colours[b])
            assert same_colour == (bins[a] == bins[b]), (values[a], values[b])


@pytest.mark.skipif(
    not classification._MAPCLASSIFY_AVAILABLE, reason="mapclassify backend only",
)
@pytest.mark.parametrize("scheme", ["natural_breaks", "fisher_jenks"])
@pytest.mark.parametrize(("values", "k"), [
    ([0, 1e9, 1e9 + 1, 1e9 + 2, 1e9 + 10], 4),
    ([0, 1e9, 1e9 + 1, 1e9 + 2, 1e9 + 10], 5),
    ([5e8, 5e8 + 1, 5e8 + 3, 2e9, 2e9 + 1, 2e9 + 50], 4),
    ([0, 1e6, 1e6 + 1, 1e6 + 2, 1e6 + 10], 3),
    ([0, 1e8 + 48, 1e8 + 43, 1e8 + 4, 1e8 + 48], 3),
])
def test_mapclassify_natural_breaks_stay_well_formed_far_from_the_minimum(monkeypatch, scheme, values, k):
    # Runs on the default mapclassify backend; its float32 FisherJenks can
    # return unsorted or duplicated class maxima for these inputs.
    import pandas as pd

    monkeypatch.setattr(classification, "_EXACT_JENKS_MAX_VALUES", 0)
    result = classification.classify_series(values, scheme, k)
    assert result.backend == "numpy"
    assert np.all(np.diff(result.breaks) > 0), result.breaks
    assert set(result.bins.tolist()) == set(range(result.k)), (result.bins, result.k)
    frame = classification.classify_choropleth(pd.DataFrame({"v": values}), "v", scheme, k)
    assert (frame["_break_low"] <= frame["v"]).all()
    assert (frame["v"] <= frame["_break_high"]).all()


@pytest.mark.parametrize("scheme", ["natural_breaks", "fisher_jenks"])
@pytest.mark.parametrize("offset", [1e5, 1e7, 1e8])
def test_offset_jenks_keeps_optimal_partition(scheme, offset):
    values = offset + np.array([0, 1, 2, 3, 50, 51, 52, 100])
    result = classification.classify_series(values, scheme, 3)
    np.testing.assert_array_equal(result.bins, [0, 0, 0, 0, 1, 1, 1, 2])
    assert sum(_sse(values[result.bins == b]) for b in range(3)) == 7


@pytest.mark.skipif(
    not classification._MAPCLASSIFY_AVAILABLE,
    reason="Install the geo extra to verify optional-backend dispatch.",
)
@pytest.mark.parametrize(("n", "backend"), [(128, "numpy"), (129, "mapclassify")])
def test_exact_jenks_budget_counts_finite_observations(n, backend):
    values = np.append(np.arange(n), np.nan)
    assert classification.classify_series(values, "fisher_jenks", 3).backend == backend
