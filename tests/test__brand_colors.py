import pytest

from siege_utilities.reporting._brand_colors import _check_text
from siege_utilities.reporting.client_branding import BrandingConfigError


def test_non_text_branding_value_raises_a_named_error() -> None:
    with pytest.raises(BrandingConfigError, match="fonts.default_font must be text"):
        _check_text(42, "fonts.default_font")


import pytest

from siege_utilities.reporting import _brand_colors


# #2020 item 3: branding stays matplotlib-independent (the hub ruled to accept
# the env divergence rather than require matplotlib). The portable core — a
# six-digit #hex, an 0x value, and an RGB three-float tuple — must parse
# identically whether or not matplotlib is installed. Alpha forms (8-digit hex,
# RGBA four-tuples) and matplotlib-only names (CSS/X11, tab:/C0) are documented
# as matplotlib-dependent and are intentionally NOT asserted portable here.
@pytest.mark.parametrize("value,expected", [
    ("#13293D", (0x13 / 255, 0x29 / 255, 0x3D / 255, 1.0)),
    ("0x13293D", (0x13 / 255, 0x29 / 255, 0x3D / 255, 1.0)),
    ((0.1, 0.2, 0.3), (0.1, 0.2, 0.3, 1.0)),
])
def test_universal_colour_forms_parse_the_same_without_matplotlib(value, expected, monkeypatch):
    if _brand_colors.toColor is None:
        pytest.skip("ReportLab (the no-matplotlib parser) is not installed")
    with_mpl = _brand_colors._rgba(value, "primary")
    # Force the no-matplotlib path and confirm the same portable forms still parse.
    monkeypatch.setattr(_brand_colors, "to_rgba", None)
    without_mpl = _brand_colors._rgba(value, "primary")
    assert with_mpl == pytest.approx(expected, abs=1e-6)
    assert without_mpl == pytest.approx(expected, abs=1e-6)
