"""Regression tests for #2163: with pandas unavailable (matplotlib/numpy present),
the six ChartGenerator rendering chains must return the documented dependency
placeholder that names pandas BEFORE touching an unavailable pandas symbol -
not a generic ``RuntimeError('... generation failed')`` wrapping
``AttributeError("'NoneType' object has no attribute 'DataFrame'")``.

The six confirmed chains (issue IDs):
  F219 create_bar_chart              F223 create_line_chart
  F224 create_pie_chart             F287 create_sparkline (-> _series_from)
  F288 create_dot_plot             F289 create_bar_chart(chart_type='stacked')

pandas-absence is pinned by patching each engine module's ``PANDAS_AVAILABLE``
and ``pd`` globals, which is exactly what the running methods read.
"""

from __future__ import annotations

import warnings

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("reportlab")

import matplotlib

matplotlib.use("Agg")

from siege_utilities import ChartGenerator
from siege_utilities.reporting.engines import bar_engine, design_geoms_engine

DICT_DATA = {"category": ["a", "b", "c"], "value": [1, 2, 3], "group": ["g", "g", "h"]}

# (label, callable factory). Each exercises one confirmed chain.
CHAINS = [
    ("F219 create_bar_chart", lambda g: g.create_bar_chart(DICT_DATA, x_column="category", y_column="value")),
    ("F289 create_bar_chart(stacked)", lambda g: g.create_bar_chart(DICT_DATA, x_column="category", y_column="value", group_by="group", chart_type="stacked")),
    ("F223 create_line_chart", lambda g: g.create_line_chart(DICT_DATA, x_column="category", y_columns=["value"])),
    ("F224 create_pie_chart", lambda g: g.create_pie_chart(DICT_DATA, labels_column="category", values_column="value")),
    ("F287 create_sparkline", lambda g: g.create_sparkline(DICT_DATA, value_column="value")),
    ("F288 create_dot_plot", lambda g: g.create_dot_plot(DICT_DATA, value_column="value", label_column="category")),
]


@pytest.fixture
def pandas_absent(monkeypatch):
    for mod in (bar_engine, design_geoms_engine):
        monkeypatch.setattr(mod, "PANDAS_AVAILABLE", False)
        monkeypatch.setattr(mod, "pd", None)
    yield


@pytest.mark.parametrize("label,call", CHAINS, ids=[c[0] for c in CHAINS])
def test_chain_without_pandas_returns_placeholder_naming_pandas(pandas_absent, label, call):
    gen = ChartGenerator()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = call(gen)
    assert result is not None, f"{label}: no placeholder returned"
    assert any("pandas" in str(w.message).lower() for w in caught), \
        f"{label}: placeholder did not name pandas; warnings={[str(w.message) for w in caught]}"


@pytest.mark.parametrize("label,call", CHAINS, ids=[c[0] for c in CHAINS])
def test_chain_without_pandas_never_generic_failure(pandas_absent, label, call):
    gen = ChartGenerator()
    try:
        call(gen)
    except Exception as exc:  # noqa: BLE001
        assert "DataFrame" not in str(exc) and "NoneType" not in str(exc), f"{label}: {exc}"
        raise


@pytest.mark.parametrize("label,call", CHAINS, ids=[c[0] for c in CHAINS])
def test_chain_with_pandas_present_still_renders(label, call):
    gen = ChartGenerator()
    assert call(gen) is not None
