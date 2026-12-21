import pytest
from pydantic import ValidationError

from siege_utilities.reporting.theming.theme import ChartDefaults


def test_unsupported_chart_palette_raises_validation_error() -> None:
    with pytest.raises(ValidationError, match="chart.palette"):
        ChartDefaults(palette="not-a-palette")
