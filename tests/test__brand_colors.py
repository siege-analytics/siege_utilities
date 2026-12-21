import pytest

from siege_utilities.reporting._brand_colors import _check_text
from siege_utilities.reporting.client_branding import BrandingConfigError


def test_non_text_branding_value_raises_a_named_error() -> None:
    with pytest.raises(BrandingConfigError, match="fonts.default_font must be text"):
        _check_text(42, "fonts.default_font")
