"""Error-path coverage (SU-4b) for siege_utilities.geo.census_data_selector.

Exercises the ``except ValueError`` guard in select_datasets_for_analysis,
which now RAISES ValueError for an invalid geography-level string (SU-1)
instead of returning an error-dict result (#1555).
"""

import pytest

from siege_utilities.geo.census_data_selector import CensusDataSelector


def test_select_datasets_raises_on_invalid_geography_level():
    sel = CensusDataSelector()
    with pytest.raises(ValueError, match="Invalid geography level"):
        sel.select_datasets_for_analysis("demographics", "not_a_level")
