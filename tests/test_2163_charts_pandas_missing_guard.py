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
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = call(gen)
    # pandas present → the REAL chart renders, NOT the pandas-missing
    # placeholder (which the absent-path emits with a 'pandas' warning). A bare
    # `is not None` passed for the placeholder too (#2538); assert no
    # pandas-missing warning fired.
    assert result is not None
    assert not any("pandas" in str(w.message).lower() for w in caught), \
        f"{label}: unexpected pandas-missing warning; {[str(w.message) for w in caught]}"


@pytest.fixture
def pandas_guard_bypassed(monkeypatch):
    """Negative control: make ``pd`` unavailable (``None``) but leave
    ``PANDAS_AVAILABLE`` True, so the dependency guard does NOT fire. This
    reproduces the pre-#2163 defect and proves the guard — not some unrelated
    code path — is what turns the crash into the documented placeholder. Per
    the issue, a test that only observes ``PANDAS_AVAILABLE=False`` is
    insufficient; this control must fail if the guard is removed or bypassed.
    """
    for mod in (bar_engine, design_geoms_engine):
        monkeypatch.setattr(mod, "pd", None)
        # PANDAS_AVAILABLE deliberately left True -> guard is bypassed.
    yield


@pytest.mark.parametrize("label,call", CHAINS, ids=[c[0] for c in CHAINS])
def test_negative_control_bypassed_guard_yields_generic_nonetype_failure(
    pandas_guard_bypassed, label, call,
):
    gen = ChartGenerator()
    with pytest.raises(RuntimeError) as excinfo:
        call(gen)
    # The exact pre-fix symptom: generic "generation failed" wrapping the
    # NoneType.DataFrame AttributeError. If the guard ran, no RuntimeError
    # would be raised at all (a placeholder would be returned) and this test
    # would fail -- which is the point of the control.
    chain = []
    exc = excinfo.value
    while exc is not None:
        chain.append(f"{type(exc).__name__}: {exc}")
        exc = exc.__cause__ or exc.__context__
    joined = " | ".join(chain)
    assert "generation failed" in str(excinfo.value).lower(), f"{label}: {joined}"
    assert "DataFrame" in joined and "NoneType" in joined, f"{label}: {joined}"
