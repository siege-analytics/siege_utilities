"""Regression tests for #2010.

Two defects in ``classify_series`` backend dispatch:

1. ``headtailbreaks`` was routed through ``mapclassify.HeadTailBreaks``, which
   takes no ``k`` argument, so the shared ``cls(values, k=k)`` construction
   raised and the scheme was unusable whenever mapclassify was installed.
2. Any mapclassify failure was re-raised, so a working numpy implementation
   was never reached.

The fix routes ``headtailbreaks`` to numpy only, and falls back to numpy on a
mapclassify failure when a numpy implementation exists (else re-raises).

A third defect (same issue): ``boxplot`` routed through ``mapclassify.BoxPlot``
emits six fixed classes with outlier bands, so a value's class index differed
from the numpy whisker classifier depending on whether mapclassify was
installed. ``boxplot`` is now numpy-only too, so bins are install-independent.
"""

import logging

import numpy as np
import pytest

from siege_utilities.geo import classification as C


VALUES = [1.0, 2, 3, 4, 5, 10, 20, 50, 100]


@pytest.mark.skipif(not C._MAPCLASSIFY_AVAILABLE, reason="mapclassify not installed")
def test_headtailbreaks_usable_and_clean_with_mapclassify(caplog):
    """With mapclassify installed, headtailbreaks must work via numpy and must
    not even attempt the mapclassify backend (no fallback warning)."""
    with caplog.at_level(logging.WARNING, logger=C.__name__):
        result = C.classify_series(VALUES, scheme="headtailbreaks", k=5)
    assert result.backend == "numpy"
    assert result.k >= 1
    assert len(result.bins) == len(VALUES)
    # No mapclassify attempt happened, so no fallback warning was emitted.
    assert not any("mapclassify backend failed" in r.message for r in caplog.records)


def test_headtailbreaks_not_routed_through_mapclassify():
    assert "headtailbreaks" not in C._MC_SCHEME_MAP


def test_numpy_scheme_falls_back_when_mapclassify_fails(monkeypatch, caplog):
    """A mapclassify failure for a scheme that has a numpy implementation must
    fall back to numpy rather than raising."""
    monkeypatch.setattr(C, "_MAPCLASSIFY_AVAILABLE", True)

    def boom(*a, **k):
        raise RuntimeError("simulated mapclassify explosion")

    monkeypatch.setattr(C, "_classify_with_mapclassify", boom)

    with caplog.at_level(logging.WARNING, logger=C.__name__):
        result = C.classify_series(VALUES, scheme="quantiles", k=3)

    assert result.backend == "numpy"
    assert len(result.bins) == len(VALUES)
    assert result.k >= 1
    assert any("falling back" in r.message for r in caplog.records)


def test_mapclassify_only_scheme_reraises_on_failure(monkeypatch):
    """A scheme with no numpy implementation (max_p) has nothing to fall back
    to, so a mapclassify failure must still raise RuntimeError."""
    monkeypatch.setattr(C, "_MAPCLASSIFY_AVAILABLE", True)
    assert "max_p" in C._MC_SCHEME_MAP
    assert "max_p" not in C._NUMPY_SCHEMES

    def boom(*a, **k):
        raise RuntimeError("simulated mapclassify explosion")

    monkeypatch.setattr(C, "_classify_with_mapclassify", boom)

    with pytest.raises(RuntimeError, match="mapclassify failed for scheme 'max_p'"):
        C.classify_series(VALUES, scheme="max_p", k=3)


def test_boxplot_not_routed_through_mapclassify():
    """#2010 defect 3: boxplot must use the numpy backend only, so its class
    indices do not depend on whether mapclassify is installed."""
    assert "boxplot" not in C._MC_SCHEME_MAP


@pytest.mark.skipif(not C._MAPCLASSIFY_AVAILABLE, reason="mapclassify not installed")
def test_boxplot_bins_install_independent(monkeypatch):
    """With mapclassify installed, boxplot bins must equal the numpy-forced
    result (same install-independent assignment) across a random sweep."""
    rng = np.random.default_rng(1455)
    for _ in range(150):
        n = int(rng.integers(6, 30))
        vals = rng.integers(0, 10, size=n)
        if len(np.unique(vals)) < 2:
            continue
        with_mc = C.classify_series(vals, scheme="boxplot", k=3)
        monkeypatch.setattr(C, "_MAPCLASSIFY_AVAILABLE", False)
        numpy_forced = C.classify_series(vals, scheme="boxplot", k=3)
        monkeypatch.setattr(C, "_MAPCLASSIFY_AVAILABLE", True)
        assert with_mc.backend == "numpy"
        assert with_mc.bins.tolist() == numpy_forced.bins.tolist()
        assert with_mc.breaks.tolist() == numpy_forced.breaks.tolist()
