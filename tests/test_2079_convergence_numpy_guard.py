"""Regression tests for #2079: ``create_convergence_diagram`` must degrade like the
module's other chart paths when numpy is unavailable - returning the placeholder
that names the missing package - instead of raising an unclear wrapped
``AttributeError: 'NoneType' object has no attribute 'linspace'``.

numpy is imported under ``composite_engine``'s pandas guard, so a missing-pandas
(or missing-numpy) install leaves the module-level ``np`` set to ``None``. The
test pins that state by patching the module global, which is how the running
``create_convergence_diagram`` sees it.
"""

from __future__ import annotations

import warnings

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("reportlab")

import matplotlib

matplotlib.use("Agg")

from siege_utilities import ChartGenerator
from siege_utilities.reporting.engines import composite_engine

SOURCES = [{"label": "A"}, {"label": "B"}]


def test_convergence_diagram_without_numpy_returns_placeholder_not_attributeerror(monkeypatch):
    # Module in its numpy-absent state (np is None when the pandas/numpy import
    # guard failed), with matplotlib available.
    monkeypatch.setattr(composite_engine, "np", None)
    gen = ChartGenerator()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = gen.create_convergence_diagram(SOURCES, title="t")

    assert result is not None  # a placeholder image, not an exception
    # The placeholder names the missing package (no silent degrade).
    assert any("numpy" in str(w.message).lower() for w in caught), [str(w.message) for w in caught]


def test_convergence_diagram_without_numpy_never_raises_nonetype(monkeypatch):
    monkeypatch.setattr(composite_engine, "np", None)
    gen = ChartGenerator()
    try:
        gen.create_convergence_diagram(SOURCES)
    except Exception as exc:  # noqa: BLE001 - we assert specifically on the message
        assert "NoneType" not in str(exc), exc
        raise


def test_convergence_diagram_with_dependencies_present_draws():
    # numpy present (normal install): the diagram renders for REAL, not the
    # numpy-missing placeholder (which the absent-path emits with a 'numpy'
    # warning). A bare `is not None` passed for the placeholder too (#2538).
    gen = ChartGenerator()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = gen.create_convergence_diagram(SOURCES, title="t")
    assert hasattr(result, "drawOn")
    assert not any("numpy" in str(w.message).lower() for w in caught), \
        [str(w.message) for w in caught]
