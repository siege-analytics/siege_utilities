from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_error_path_coverage import find_test_files  # noqa: E402


def test_import_discovery_is_added_even_when_filename_match_exists(tmp_path):
    named = tmp_path / "test_1518_trend_classifier_nan_and_ties.py"
    named.write_text("def test_nan_stays_unknown(): pass\n", encoding="utf-8")
    bundled = tmp_path / "test_timeseries_errors.py"
    bundled.write_text(
        "from siege_utilities.geo.timeseries.trend_classifier import classify_trends\n"
        "def test_invalid_input_raises(): pass\n",
        encoding="utf-8",
    )

    found = find_test_files(
        Path("siege_utilities/geo/timeseries/trend_classifier.py"), tmp_path
    )

    assert found == [named, bundled]
