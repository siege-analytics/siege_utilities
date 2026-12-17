"""
Library-wide default values for siege_utilities settings.

Categories are documented with comments. New defaults should be added
to the appropriate section. The dict is flat — no nesting.

Trial run: CRS/geo + Census defaults. Future PRs add remaining categories.
"""

__all__ = [
    'DEFAULTS',
]

# Every key here is read through ``settings`` by the code it governs (enforced
# by tests/test_1538_*). Advertising a setting the library never consults is a
# silent lie to operators, so unused keys are removed rather than declared
# (#1538). WEB_CRS, DISTANCE_UNITS, CENSUS_DEFAULT_VINTAGE, SPATIAL_BACKEND,
# TABULAR_ENGINE and DATABRICKS_SECRET_SCOPE were removed for this reason.
DEFAULTS: dict = {
    # ── Coordinate Reference Systems ──
    "STORAGE_CRS": 4269,          # NAD83 — what Census TIGER ships as
    "PROJECTION_CRS": 2163,       # US National Atlas Equal Area (meters)
    "INPUT_CRS": 4269,            # Assumed CRS for incoming data without metadata

    # ── Census / TIGER ──
    "CENSUS_TIMEOUT": 45,         # Seconds per Census API/download request
    "CENSUS_RETRY_ATTEMPTS": 5,
    "CENSUS_CACHE_TIMEOUT": 86400,  # 24 hours
    "CENSUS_DEFAULT_YEAR": 2023,  # Deterministic default vintage (not wall-clock)

    # ── Databricks / LakeBase ──
    "LAKEBASE_PORT": 5432,
    "LAKEBASE_SSLMODE": "require",
}
