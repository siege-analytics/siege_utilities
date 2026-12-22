"""Regression tests for #1615 (items 1 and 2).

1. The >5 MB "reduce quality" path rewrote the same ``BytesIO`` without
   truncating, so ``getvalue()`` returned the shorter low-DPI PNG followed by
   the tail of the original — a corrupt double-PNG that was never smaller.
2. Several chart engine methods opened a pyplot figure and then re-raised on an
   error without closing it, leaking figures in long-running processes.

The global-style reset (item 3) overlaps #2270 and is handled separately.
"""

import io

import pytest

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
np = pytest.importorskip("numpy")  # noqa: E402

from siege_utilities.reporting.chart_generator import ChartGenerator  # noqa: E402

_PNG_IEND = b"IEND"


@pytest.fixture(autouse=True)
def _close_stray_figures():
    plt.close("all")
    yield
    plt.close("all")


def test_oversized_png_reduction_yields_one_clean_png():
    """The reduction path must return a single, valid, smaller PNG.

    Pre-fix: the second save overwrote the start of the same buffer, leaving the
    original's tail after the new ``IEND`` — two ``IEND`` markers and no size
    drop.
    """
    engine = ChartGenerator(image_output="png")
    engine.default_dpi = 200  # first save of the figure below exceeds 5 MB

    fig, ax = plt.subplots(figsize=(12, 10))
    rng = np.random.default_rng(0)
    ax.imshow(rng.integers(0, 255, size=(2400, 2400, 3), dtype=np.uint8), aspect="auto")
    ax.axis("off")

    # Size of the first (DPI 200) render, for the "actually smaller" check.
    probe = io.BytesIO()
    fig.savefig(probe, format="png", dpi=200)
    first_size = len(probe.getvalue())
    assert first_size > engine._PNG_SIZE_LIMIT, "fixture must exceed the PNG size limit"

    png = engine._matplotlib_to_reportlab_image(fig, width=6.0, height=5.0)

    assert isinstance(png, (bytes, bytearray))
    assert png.count(_PNG_IEND) == 1, "corrupt double-PNG (trailing garbage after IEND)"
    assert len(png) < first_size, "reduction path did not shrink the PNG"
    # The bytes are a single valid PNG that PIL can fully load.
    from PIL import Image as PILImage

    PILImage.open(io.BytesIO(bytes(png))).load()


def test_failing_scatter_does_not_leak_a_figure():
    """The named falsifier (#1615): a failing ``create_scatter_plot`` must not
    leave an open figure. The failure (missing ``y_column``) occurs after the
    figure is created."""
    engine = ChartGenerator()
    plt.close("all")
    before = set(plt.get_fignums())

    with pytest.raises(RuntimeError):
        engine.create_scatter_plot(
            data={"x": [1, 2, 3]}, x_column="x", y_column="missing",
            title="t", width=4.0, height=3.0,
        )

    assert not (set(plt.get_fignums()) - before), "leaked a figure on the error path"


# Valid calls per method: each reaches figure creation and plotting, then the
# patched converter raises — deterministically exercising the post-creation
# error path regardless of where a data error would otherwise land.
_VALID_CALLS = {
    "scatter": lambda e: e.create_scatter_plot(
        data={"x": [1, 2, 3], "y": [4, 5, 6]}, x_column="x", y_column="y",
        title="t", width=4.0, height=3.0),
    "line": lambda e: e.create_line_chart(
        data={"x": [1, 2, 3], "y": [4, 5, 6]}, x_column="x", y_columns=["y"],
        title="t", width=4.0, height=3.0),
    "pie": lambda e: e.create_pie_chart(
        data={"label": ["a", "b"], "val": [1, 2]}, labels_column="label",
        values_column="val", title="t", width=4.0, height=3.0),
}


@pytest.mark.parametrize("name", sorted(_VALID_CALLS))
def test_converter_failure_after_plotting_does_not_leak(name, monkeypatch):
    """If ``_matplotlib_to_reportlab_image`` raises after the figure is built,
    the method's error path must still close the figure."""
    engine = ChartGenerator()

    def boom(*a, **k):
        raise ValueError("converter failure")

    monkeypatch.setattr(engine, "_matplotlib_to_reportlab_image", boom)
    plt.close("all")
    before = set(plt.get_fignums())

    with pytest.raises(RuntimeError):
        _VALID_CALLS[name](engine)

    leaked = set(plt.get_fignums()) - before
    assert not leaked, f"{name}: leaked {len(leaked)} figure(s) on the error path"
