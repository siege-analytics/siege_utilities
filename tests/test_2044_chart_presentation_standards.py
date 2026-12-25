"""Behavioural tests for the #2044 chart presentation-standard options.

These assert the *formatting behaviour* produced by the opt-in params
(``x_label``/``y_label``/``x_tick_format``/``y_tick_format``/``value_labels``/
``max_xticks``) — rendered axis titles, the tick formatter's output text,
whether value-label artists exist, and how many category tick labels survive
thinning — never merely that a keyword was accepted. Back-compatibility is
checked explicitly: with no new args the output is unchanged for the small
charts callers already rely on.

No image comparison: charts are captured as the constructed matplotlib Figure
just before the ReportLab boundary (as in test_chart_engines_labels_and_dashboard).
"""

from types import SimpleNamespace

import pytest

from siege_utilities.reporting.engines import bar_engine, base_engine
from siege_utilities.reporting.engines.bar_engine import (
    _default_big_number_formatter,
    _resolve_tick_formatter,
    _should_draw_value_labels,
    _thin_tick_labels,
)
from siege_utilities.reporting.chart_types import ChartParameterError


class ChartHarness(bar_engine.BarChartMixin):
    """Return the constructed figure instead of a ReportLab image."""

    default_dpi = 72
    default_colors = {'primary': '#0077cc'}
    color_palette = ['#0077cc', '#ff6633', '#33aa55']

    def _matplotlib_to_reportlab_image(self, fig, width, height):
        return fig

    def _create_placeholder_chart(self, width, height, missing):  # pragma: no cover
        raise AssertionError("placeholder should not be reached in these tests")


@pytest.fixture
def charts(monkeypatch):
    figure_module = pytest.importorskip('matplotlib.figure')
    figures = []

    def subplots(rows=1, cols=1, **kwargs):
        fig = figure_module.Figure(**kwargs)
        figures.append(fig)
        return fig, fig.subplots(rows, cols)

    plotting = SimpleNamespace(subplots=subplots, tight_layout=lambda: None,
                               close=lambda fig: fig.clear(),
                               setp=_setp)
    monkeypatch.setattr(bar_engine, 'plt', plotting)
    monkeypatch.setattr(bar_engine, 'MATPLOTLIB_AVAILABLE', True)
    yield ChartHarness()
    for fig in figures:
        fig.clear()


def _setp(labels, **kwargs):
    """Minimal ``plt.setp`` over a sequence of tick-label artists."""
    for label in labels:
        for key, value in kwargs.items():
            getattr(label, 'set_' + key)(value)


# ── Pure helpers ──────────────────────────────────────────────────────────────

def test_resolve_tick_formatter_from_format_spec():
    fmt = _resolve_tick_formatter(',.0f')
    assert fmt(38000, 0) == '38,000'
    assert fmt(float('nan'), 0) == ''


def test_resolve_tick_formatter_from_callable():
    fmt = _resolve_tick_formatter(lambda v: f"${v/1000:.0f}k")
    assert fmt(38000, 0) == '$38k'


def test_resolve_tick_formatter_none_is_none():
    assert _resolve_tick_formatter(None) is None


def test_resolve_tick_formatter_rejects_bad_type():
    with pytest.raises(ChartParameterError):
        _resolve_tick_formatter(object())


def test_default_big_number_formatter_only_for_large_values():
    assert _default_big_number_formatter([1, 2, 999]) is None
    fmt = _default_big_number_formatter([5, 38000, 12])
    assert fmt is not None
    assert fmt(38000, 0) == '38,000'
    assert fmt(1234.5, 0) == '1,234.50'


def test_should_draw_value_labels_modes():
    assert _should_draw_value_labels(True, 100) is True
    assert _should_draw_value_labels(False, 1) is False
    assert _should_draw_value_labels('auto', 15) is True
    assert _should_draw_value_labels('auto', 16) is False
    with pytest.raises(ChartParameterError):
        _should_draw_value_labels('sometimes', 3)


def test_thin_tick_labels_keeps_first_and_every_nth():
    labels = [str(i) for i in range(30)]
    thinned = _thin_tick_labels(labels, 15)
    assert thinned[0] == '0'
    assert sum(1 for t in thinned if t) <= 15
    # Untouched when already under the cap.
    assert _thin_tick_labels(['a', 'b'], 15) == ['a', 'b']


# ── Item 2: axis titles ─────────────────────────────────────────────────────

def test_axis_titles_default_to_columns(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [1, 2]}, 'name', 'value')
    ax = fig.axes[0]
    assert ax.get_xlabel() == 'name'
    assert ax.get_ylabel() == 'value'


def test_axis_titles_override(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [1, 2]}, 'name', 'value',
                                  x_label='Store', y_label='Revenue (USD)')
    ax = fig.axes[0]
    assert ax.get_xlabel() == 'Store'
    assert ax.get_ylabel() == 'Revenue (USD)'


def test_axis_titles_override_horizontal_maps_to_visual_axes(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [1, 2]}, 'name', 'value',
                                  chart_type='horizontal',
                                  x_label='Revenue', y_label='Store')
    ax = fig.axes[0]
    assert ax.get_xlabel() == 'Revenue'
    assert ax.get_ylabel() == 'Store'


def test_line_axis_titles_override(charts):
    fig = charts.create_line_chart({'day': [1, 2, 3], 'hits': [10, 20, 30]},
                                   x_column='day', y_columns=['hits'],
                                   x_label='Day', y_label='Hits')
    ax = fig.axes[0]
    assert ax.get_xlabel() == 'Day'
    assert ax.get_ylabel() == 'Hits'


# ── Item 3: formatted tick increments ───────────────────────────────────────

def test_value_axis_gets_thousands_separator_default_when_large(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [38000, 52000]},
                                  'name', 'value')
    formatter = fig.axes[0].yaxis.get_major_formatter()
    assert formatter(38000, 0) == '38,000'


def test_value_axis_untouched_for_small_numbers(charts):
    import matplotlib.ticker as mticker
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [3, 5]}, 'name', 'value')
    # No custom FuncFormatter installed for small magnitudes (default kept).
    assert not isinstance(fig.axes[0].yaxis.get_major_formatter(), mticker.FuncFormatter)


def test_explicit_y_tick_format_applies_even_for_small_numbers(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [0.48, 0.52]},
                                  'name', 'value', y_tick_format='.0%')
    assert fig.axes[0].yaxis.get_major_formatter()(0.48, 0) == '48%'


def test_horizontal_value_axis_is_x(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [38000, 52000]},
                                  'name', 'value', chart_type='horizontal')
    assert fig.axes[0].xaxis.get_major_formatter()(38000, 0) == '38,000'


def test_line_value_axis_thousands_default(charts):
    fig = charts.create_line_chart({'day': [1, 2, 3], 'hits': [10000, 20000, 30000]},
                                   x_column='day', y_columns=['hits'])
    assert fig.axes[0].yaxis.get_major_formatter()(20000, 0) == '20,000'


# ── Item 4: readable value labels ───────────────────────────────────────────

def _bar_data(n):
    return {'name': [f"c{i}" for i in range(n)], 'value': [i + 1 for i in range(n)]}


def test_value_labels_auto_drawn_when_few(charts):
    fig = charts.create_bar_chart(_bar_data(5), 'name', 'value')  # default 'auto'
    assert len(fig.axes[0].texts) == 5


def test_value_labels_auto_dropped_when_many(charts):
    fig = charts.create_bar_chart(_bar_data(40), 'name', 'value')  # default 'auto'
    assert len(fig.axes[0].texts) == 0


def test_value_labels_true_forces_labels_on_dense_chart(charts):
    fig = charts.create_bar_chart(_bar_data(40), 'name', 'value', value_labels=True)
    assert len(fig.axes[0].texts) == 40


def test_value_labels_false_suppresses(charts):
    fig = charts.create_bar_chart(_bar_data(3), 'name', 'value', value_labels=False)
    assert len(fig.axes[0].texts) == 0


def test_value_labels_invalid_raises(charts):
    with pytest.raises(RuntimeError):
        charts.create_bar_chart(_bar_data(3), 'name', 'value', value_labels='maybe')


# ── Item 5: x-tick thinning ─────────────────────────────────────────────────

def test_many_category_labels_thinned_by_default(charts):
    fig = charts.create_bar_chart(_bar_data(30), 'name', 'value')
    labels = [t.get_text() for t in fig.axes[0].get_xticklabels()]
    assert any(labels)                       # some labels remain
    assert sum(1 for t in labels if t) <= 15  # thinned to the default cap
    assert labels[0] == 'c0'                  # first category still labelled


def test_max_xticks_respected(charts):
    fig = charts.create_bar_chart(_bar_data(30), 'name', 'value', max_xticks=6)
    labels = [t.get_text() for t in fig.axes[0].get_xticklabels()]
    assert 0 < sum(1 for t in labels if t) <= 6


def test_few_categories_not_thinned(charts):
    fig = charts.create_bar_chart(_bar_data(4), 'name', 'value')
    labels = [t.get_text() for t in fig.axes[0].get_xticklabels()]
    assert labels == ['c0', 'c1', 'c2', 'c3']


# ── Back-compatibility: no new args ⇒ unchanged behaviour ────────────────────

def test_backcompat_small_bar_chart_unchanged(charts):
    fig = charts.create_bar_chart({'name': ['A', 'B'], 'value': [10, 20]}, 'name', 'value')
    ax = fig.axes[0]
    assert ax.get_xlabel() == 'name' and ax.get_ylabel() == 'value'
    assert [t.get_text() for t in ax.texts] == ['10', '20']
    assert [t.get_text() for t in ax.get_xticklabels()] == ['A', 'B']


# ── generate_chart_from_dataframe forwards the options ───────────────────────

class _Recorder:
    def __init__(self):
        self.kind = None
        self.kwargs = None

    def create_bar_chart(self, **kwargs):
        self.kind, self.kwargs = 'bar', kwargs
        return 'bar'

    def create_line_chart(self, **kwargs):
        self.kind, self.kwargs = 'line', kwargs
        return 'line'

    def create_pie_chart(self, **kwargs):  # pragma: no cover - not exercised here
        self.kind, self.kwargs = 'pie', kwargs
        return 'pie'


def _generate(recorder, **kwargs):
    import pandas as pd
    df = pd.DataFrame({'name': ['A', 'B'], 'value': [38000, 52000]})
    return base_engine.BaseChartEngine.generate_chart_from_dataframe(
        recorder, df, x_column='name', y_columns=['value'], **kwargs)


def test_generate_forwards_presentation_options_to_bar():
    rec = _Recorder()
    _generate(rec, chart_type='bar', x_label='Store', y_tick_format=',.0f',
              value_labels=False, max_xticks=8)
    assert rec.kind == 'bar'
    assert rec.kwargs['x_label'] == 'Store'
    assert rec.kwargs['y_tick_format'] == ',.0f'
    assert rec.kwargs['value_labels'] is False
    assert rec.kwargs['max_xticks'] == 8


def test_generate_forwards_axis_options_to_line_without_value_labels():
    rec = _Recorder()
    _generate(rec, chart_type='line', y_label='Hits', max_xticks=12)
    assert rec.kind == 'line'
    assert rec.kwargs['y_label'] == 'Hits'
    assert rec.kwargs['max_xticks'] == 12
    # value_labels is bar-only; it must not be forwarded to the line chart.
    assert 'value_labels' not in rec.kwargs


def test_generate_defaults_are_backcompat():
    rec = _Recorder()
    _generate(rec, chart_type='bar')
    assert rec.kwargs['x_label'] is None and rec.kwargs['y_label'] is None
    assert rec.kwargs['value_labels'] == 'auto'
    assert rec.kwargs['max_xticks'] is None
