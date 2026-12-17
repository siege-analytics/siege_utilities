"""Design-language options on ``create_bar_chart`` / ``create_line_chart`` (#3776).

These options are additive and opt-in: with their defaults the generic Siege
behaviour is unchanged, so every test pairs the opted-in behaviour against the
default (tamper) to keep the coverage non-vacuous.

The harness returns the constructed matplotlib figure before the ReportLab
boundary (no rendering, no reportlab), mirroring
``test_chart_engines_labels_and_dashboard``.
"""

from types import SimpleNamespace

import pandas as pd
import pytest
from matplotlib.colors import to_rgba

from siege_utilities.reporting.engines import bar_engine


class ChartHarness(bar_engine.BarChartMixin):
    """Return constructed figures before the ReportLab/rendering boundary."""

    default_dpi = 72
    default_colors = {'primary': '#0077cc'}
    color_palette = ['#0077cc', '#ff6633', '#33aa55']
    branding_config = {}

    def _matplotlib_to_reportlab_image(self, fig, width, height):
        return fig


@pytest.fixture
def charts(monkeypatch):
    figure_module = pytest.importorskip('matplotlib.figure')
    figures = []

    def subplots(rows=1, cols=1, **kwargs):
        fig = figure_module.Figure(**kwargs)
        figures.append(fig)
        return fig, fig.subplots(rows, cols)

    plotting = SimpleNamespace(subplots=subplots, tight_layout=lambda: None,
                               setp=lambda *a, **k: None,
                               close=lambda fig: fig.clear())
    monkeypatch.setattr(bar_engine, 'plt', plotting)
    monkeypatch.setattr(bar_engine, 'MATPLOTLIB_AVAILABLE', True)
    yield ChartHarness()
    for fig in figures:
        fig.clear()


def _texts(ax):
    return [text.get_text() for text in ax.texts]


# ── direct_labels: labels over legends ───────────────────────────────────────

def test_bar_direct_labels_suppresses_legend_but_default_keeps_it(charts):
    data = pd.DataFrame({'name': ['A', 'A', 'B', 'B'],
                         'group': ['Today', 'Baseline', 'Today', 'Baseline'],
                         'value': [10, 8, 20, 18]})
    with_labels = charts.create_bar_chart(data, 'name', 'value', group_by='group',
                                          direct_labels=True)
    assert with_labels.axes[0].get_legend() is None       # opted in: no legend
    # The bar-top value labels are still present (the direct labels).
    assert _texts(with_labels.axes[0]) == ['10', '20', '8', '18']

    default = charts.create_bar_chart(data, 'name', 'value', group_by='group')
    assert default.axes[0].get_legend() is not None        # tamper: legend returns


# ── gap_policy: absence ≠ zero ───────────────────────────────────────────────

def test_bar_gap_policy_nan_makes_a_gap_not_a_zero(charts):
    # An object column so the None survives to the engine (a numeric column
    # would already be NaN); this is the "None stays a gap" acceptance case.
    data = pd.DataFrame({'name': ['A', 'B']})
    data['value'] = pd.Series([None, 5], dtype=object)

    fig = charts.create_bar_chart(data, 'name', 'value', gap_policy='nan')
    ax = fig.axes[0]
    heights = [bar.get_height() for bar in ax.patches]
    assert heights[1] == 5
    assert heights[0] != 0 and heights[0] != heights[0]    # NaN, never zero-filled
    assert _texts(ax) == ['5']                              # the gap is not labelled


def test_bar_default_gap_policy_does_not_silently_zero_fill_none(charts):
    # Tamper: without gap_policy='nan' the None is not plottable — the engine
    # fails loud (it never substitutes a zero).
    data = pd.DataFrame({'name': ['A', 'B']})
    data['value'] = pd.Series([None, 5], dtype=object)
    with pytest.raises(RuntimeError, match='Chart generation failed'):
        charts.create_bar_chart(data, 'name', 'value')


def test_line_gap_policy_nan_breaks_the_line(charts):
    data = pd.DataFrame({'t': [0, 1, 2]})
    data['v'] = pd.Series([1, None, 3], dtype=object)
    fig = charts.create_line_chart(data, 't', ['v'], gap_policy='nan')
    ydata = list(fig.axes[0].lines[0].get_ydata())
    assert ydata[0] == 1 and ydata[2] == 3
    assert ydata[1] != ydata[1]                             # NaN gap, not 0


# ── categorical_palette: arbitrary user palette (e.g. Okabe–Ito) ─────────────

def test_bar_categorical_palette_overrides_colours(charts):
    okabe = ['#E69F00', '#56B4E9', '#009E73']
    data = pd.DataFrame({'name': ['A', 'A', 'B', 'B'],
                         'group': ['x', 'y', 'x', 'y'],
                         'value': [1, 2, 3, 4]})
    fig = charts.create_bar_chart(data, 'name', 'value', group_by='group',
                                  categorical_palette=okabe)
    containers = fig.axes[0].containers
    assert containers[0][0].get_facecolor() == to_rgba('#E69F00')
    assert containers[1][0].get_facecolor() == to_rgba('#56B4E9')

    # Tamper: the default palette's first colour is the generator primary.
    default = charts.create_bar_chart(data, 'name', 'value', group_by='group')
    assert default.axes[0].containers[0][0].get_facecolor() == to_rgba('#0077cc')


def test_single_bar_uses_categorical_palette_first_colour(charts):
    data = pd.DataFrame({'name': ['A', 'B'], 'value': [1, 2]})
    fig = charts.create_bar_chart(data, 'name', 'value',
                                  categorical_palette=['#E69F00', '#56B4E9'])
    assert fig.axes[0].patches[0].get_facecolor() == to_rgba('#E69F00')


# ── per-datum diverging colour / glyphs / worst-first (horizontal) ───────────

def test_horizontal_per_datum_diverging_colours_by_delta_sign(charts):
    data = pd.DataFrame({'store': ['A', 'B', 'C'], 'value': [30, 20, 10]})
    fig = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                  deltas=[5, -3, 0])
    colours = [bar.get_facecolor() for bar in fig.axes[0].patches]
    assert colours[0] == to_rgba(bar_engine.BarChartMixin._DIVERGING_UP)
    assert colours[1] == to_rgba(bar_engine.BarChartMixin._DIVERGING_DOWN)
    assert colours[2] == to_rgba(bar_engine.BarChartMixin._DIVERGING_NEUTRAL)

    # Tamper: no deltas → every bar is the single-series primary colour.
    default = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal')
    assert {bar.get_facecolor() for bar in default.axes[0].patches} == {to_rgba('#0077cc')}


def test_horizontal_glyphs_prefix_labels_by_sign(charts):
    data = pd.DataFrame({'store': ['A', 'B', 'C'], 'value': [30, 20, 10]})
    fig = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                  deltas=[5, -3, 0], glyphs=('▲', '▼'))
    assert _texts(fig.axes[0]) == ['▲ 30', '▼ 20', '10']

    # Tamper: no glyphs → labels carry no up/down prefix.
    default = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                      deltas=[5, -3, 0])
    assert _texts(default.axes[0]) == ['30', '20', '10']


def test_horizontal_sort_worst_first_orders_and_inverts_axis(charts):
    data = pd.DataFrame({'store': ['A', 'B', 'C'], 'value': [30, 20, 10]})
    fig = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                  deltas=[5, -3, -9], sort='worst_first')
    ax = fig.axes[0]
    # Worst (most negative delta, store C) is first; axis inverted so it is on top.
    assert [t.get_text() for t in ax.get_yticklabels()] == ['C', 'B', 'A']
    assert ax.yaxis_inverted()

    default = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                      deltas=[5, -3, -9])
    assert [t.get_text() for t in default.axes[0].get_yticklabels()] == ['A', 'B', 'C']


def test_horizontal_per_datum_colors_take_precedence(charts):
    data = pd.DataFrame({'store': ['A', 'B'], 'value': [30, 20]})
    fig = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                  per_datum_colors=['#111111', '#222222'])
    colours = [bar.get_facecolor() for bar in fig.axes[0].patches]
    assert colours == [to_rgba('#111111'), to_rgba('#222222')]


def test_horizontal_diverging_reads_branding_channels(charts):
    charts.branding_config = {'chart_up': '#AA0000', 'chart_down': '#00AA00'}
    data = pd.DataFrame({'store': ['A', 'B'], 'value': [30, 20]})
    fig = charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                  deltas=[1, -1])
    colours = [bar.get_facecolor() for bar in fig.axes[0].patches]
    assert colours == [to_rgba('#AA0000'), to_rgba('#00AA00')]


# ── line direct_labels: end labels over a legend ─────────────────────────────

def test_line_direct_labels_suppresses_legend_and_labels_line_ends(charts):
    data = pd.DataFrame({'t': [0, 1, 2], 'north': [1, 2, 3], 'south': [3, 2, 1]})
    fig = charts.create_line_chart(data, 't', ['north', 'south'], direct_labels=True)
    ax = fig.axes[0]
    assert ax.get_legend() is None
    assert set(t.get_text().strip() for t in ax.texts) == {'north', 'south'}

    default = charts.create_line_chart(data, 't', ['north', 'south'])
    assert default.axes[0].get_legend() is not None


# ── invalid options fail loud (never a silent wrong chart) ───────────────────

@pytest.mark.parametrize('kwargs', [
    {'deltas': [1, 2]},                                  # deltas without horizontal
    {'gap_policy': 'bogus'},                             # unknown gap policy
    {'categorical_palette': []},                         # empty palette
])
def test_invalid_options_raise(charts, kwargs):
    data = pd.DataFrame({'name': ['A', 'B'], 'value': [1, 2]})
    with pytest.raises(RuntimeError, match='Chart generation failed'):
        charts.create_bar_chart(data, 'name', 'value', **kwargs)


def test_deltas_length_mismatch_raises(charts):
    data = pd.DataFrame({'store': ['A', 'B', 'C'], 'value': [1, 2, 3]})
    with pytest.raises(RuntimeError, match='Chart generation failed'):
        charts.create_bar_chart(data, 'store', 'value', chart_type='horizontal',
                                deltas=[1, 2])
