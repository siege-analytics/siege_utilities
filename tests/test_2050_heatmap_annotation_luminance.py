"""The plain-matplotlib heatmap annotation colour matches seaborn (#2050 item 2).

The fallback scored annotation contrast from the raw sRGB channels, so mid-range
cells (e.g. the middle of ``YlOrRd``) came out above the 0.408 threshold and got
black text where seaborn — which linearises the channels per W3C — uses white.
"""
from __future__ import annotations

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pandas")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from siege_utilities.reporting._heatmap import matplotlib_heatmap, _relative_luminance  # noqa: E402


def _text_colours(frame):
    fig, ax = plt.subplots()
    try:
        matplotlib_heatmap(ax, frame)
        return {t.get_text(): t.get_color() for t in ax.texts}
    finally:
        plt.close(fig)


def test_midrange_cell_gets_white_text_like_seaborn():
    # With a 0..2 range, the middle cell maps to YlOrRd(0.5), a mid-orange whose
    # linearised luminance (0.40) is below 0.408 -> white, though its raw-sRGB
    # luminance (0.62) is above it -> black (the pre-#2050 bug).
    colours = _text_colours(pd.DataFrame([[0, 1, 2]], index=["r"], columns=["a", "b", "c"]))
    assert colours["1"] == "white", colours
    # Sanity: the threshold still works both ways — light cell dark text, dark
    # cell light text.
    assert colours["0"] == "black", colours   # light yellow
    assert colours["2"] == "white", colours   # dark red


def test_relative_luminance_linearises_like_seaborn():
    sns_matrix = pytest.importorskip("seaborn.matrix")
    # Match seaborn's relative_luminance across a spread of colours.
    for colour in [(0.992, 0.549, 0.234), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0),
                   (0.5, 0.5, 0.5), (0.1, 0.8, 0.3)]:
        assert _relative_luminance(*colour) == pytest.approx(
            sns_matrix.relative_luminance(colour), abs=1e-9), colour


def test_raw_srgb_luminance_would_have_picked_black_for_the_midrange_cell():
    # Document the bug the linearisation fixes: the old raw-sRGB formula scores
    # the mid-orange above 0.408, which would have chosen black text.
    r, g, b = 0.992, 0.549, 0.234
    raw = 0.2126 * r + 0.7152 * g + 0.0722 * b
    assert raw > 0.408  # old formula -> black
    assert _relative_luminance(r, g, b) <= 0.408  # linearised -> white
