"""Error-path coverage (SU-4b) for reporting.examples.comprehensive_mapping_example.

``create_comprehensive_powerpoint`` renders a fixed set of maps and reads each
from its ``maps_dict`` argument (``bivariate_map``, ``marker_map``, ...). An
empty dict therefore raises ``KeyError`` for the first missing key.

This asserts that specific ``KeyError`` rather than a bare
``pytest.raises(Exception)`` (#1582). Before #1927 the function constructed
``PowerPointGenerator()`` with no ``client_name`` and raised ``TypeError`` on
every input, before reaching any map access — a defect the old broad assertion
hid because ``TypeError`` is also an ``Exception``. Pinning the type keeps that
class of regression from passing silently.
"""
import pytest

# The PowerPoint generator requires python-pptx; without it the function raises
# ImportError from the constructor (a different, environment-driven failure),
# so pin the behavioural contract only where the dependency is present.
pytest.importorskip("pptx")

from siege_utilities.reporting.examples.comprehensive_mapping_example import (  # noqa: E402
    create_comprehensive_powerpoint,
)


def test_create_comprehensive_powerpoint_raises_keyerror_on_empty_maps_dict():
    with pytest.raises(KeyError, match="bivariate_map"):
        create_comprehensive_powerpoint({})
