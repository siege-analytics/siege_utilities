"""Dependency-free sample-data registry constants (#1616).

``SAMPLE_DATASETS`` (the catalog), ``CENSUS_SAMPLES`` and ``SYNTHETIC_SAMPLES``
(its two partitions) are pure data — a dict of string metadata and two lists of
strings. They lived in ``reference.sample_data``, which imports pandas and
numpy at module top (the generators need them), so on a minimal install the
lazy loader handed back a dependency *stub function* instead of the real
mapping: ``siege_utilities.SAMPLE_DATASETS.keys()`` raised
``AttributeError: 'function' object has no attribute 'keys'``.

They are defined here (stdlib only, no third-party imports) and re-exported
from ``sample_data`` unchanged, so they can be named on a core install while
``sample_data``'s generator functions stay gated behind ``[data]``.
"""

from __future__ import annotations

__all__ = ["CENSUS_SAMPLES", "SAMPLE_DATASETS", "SYNTHETIC_SAMPLES"]

# Dataset definitions
SAMPLE_DATASETS = {
    "census_tract_sample": {
        "description": "Sample Census tract with real boundaries and synthetic population",
        "size": "~1-5 MB",
        "type": "geospatial",
        "variables": ["demographics", "housing", "income", "geometry"],
        "source": "census_synthetic",
        "available": False,  # C9/C10 #1360: advertised but not implemented
    },
    "census_county_sample": {
        "description": "Sample county with multiple tracts and synthetic businesses",
        "size": "~5-15 MB",
        "type": "geospatial",
        "variables": ["demographics", "businesses", "geometry"],
        "source": "census_synthetic",
        "available": False,  # C9/C10 #1360: advertised but not implemented
    },
    "metropolitan_sample": {
        "description": "Metropolitan area with multiple counties and comprehensive data",
        "size": "~20-50 MB",
        "type": "geospatial",
        "variables": ["demographics", "businesses", "housing", "transportation"],
        "source": "census_synthetic",
        "available": False,  # C9/C10 #1360: advertised but not implemented
    },
    "synthetic_population": {
        "description": "Synthetic population matching Census standards and demographic patterns",
        "size": "~1-10 MB",
        "type": "tabular",
        "variables": ["names", "age_groups", "race", "hispanic_origin", "sex", "income_brackets", "education_attainment"],
        "source": "synthetic",
        "available": True,
    },
    "synthetic_businesses": {
        "description": "Synthetic business data with realistic industry patterns",
        "size": "~1-5 MB",
        "type": "tabular",
        "variables": ["names", "industries", "sizes", "locations", "revenue"],
        "source": "synthetic",
        "available": True,
    },
    "synthetic_housing": {
        "description": "Synthetic housing data with realistic property patterns",
        "size": "~1-5 MB",
        "type": "tabular",
        "variables": ["addresses", "values", "types", "features", "coordinates"],
        "source": "synthetic",
        "available": True,
    }
}

CENSUS_SAMPLES = ["census_tract_sample", "census_county_sample", "metropolitan_sample"]
SYNTHETIC_SAMPLES = ["synthetic_population", "synthetic_businesses", "synthetic_housing"]
