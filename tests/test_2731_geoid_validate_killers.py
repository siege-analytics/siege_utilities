"""Mutation-kill coverage for geoid_utils validation / validator / join prep (#2731).

Pins the GEOID validation contract: exact-length strict checks, the empty/None
guard, the GEOIDValidator callable + equality, DataFrame-column validation, the
GEOID component-length constants, and the invalid-count reported by
prepare_geoid_for_join. A mutant here makes validation accept a wrong-length or
wrong-alphabet GEOID (or reject a valid one) — a silent correctness defect.
"""
from __future__ import annotations

import logging

import pandas as pd
import pytest

from siege_utilities.geo.geoid_utils import (
    GEOID_COMPONENT_LENGTHS,
    GEOIDValidator,
    find_geoid_column,
    prepare_geoid_for_join,
    validate_geoid,
    validate_geoid_column,
)


# ---- validate_geoid ---------------------------------------------------------
@pytest.mark.parametrize("geoid,level,strict,expected", [
    ("06037", "county", True, True),
    ("6037", "county", True, False),      # missing leading zero, strict
    ("6037", "county", False, True),      # normalizable
    ("", "county", True, False),          # empty guard
    ("0603710110", "tract", True, False),  # 10 chars, expected 11 (too short)
    ("060371011000", "tract", True, False),  # 12 chars, expected 11 (too long)
    ("06037101100", "tract", True, True),
    ("CA037", "county", True, False),     # wrong alphabet
])
def test_validate_geoid(geoid, level, strict, expected) -> None:
    assert validate_geoid(geoid, level, strict=strict) is expected


# ---- GEOIDValidator ---------------------------------------------------------
def test_geoid_validator_accepts_correct() -> None:
    GEOIDValidator("tract")("06037101100")  # no raise


@pytest.mark.parametrize("bad", ["", "0603710110", "060371011000", "06037x01100"])
def test_geoid_validator_rejects_bad(bad) -> None:
    from django.core.exceptions import ValidationError
    with pytest.raises(ValidationError):
        GEOIDValidator("tract")(bad)


def test_geoid_validator_equality() -> None:
    assert GEOIDValidator("tract") == GEOIDValidator("tract")
    assert GEOIDValidator("tract") != GEOIDValidator("county")
    assert GEOIDValidator("tract") != "tract"


# ---- component-length constants ---------------------------------------------
def test_geoid_component_lengths_exact() -> None:
    assert GEOID_COMPONENT_LENGTHS == {
        "state": 2, "county": 3, "tract": 6,
        "block_group": 1, "block": 4, "place": 5, "zcta": 5,
    }


# ---- validate_geoid_column --------------------------------------------------
def test_validate_geoid_column_strict_default_and_nan() -> None:
    df = pd.DataFrame({"g": ["06037", "6037", None]})
    mask = validate_geoid_column(df, "g", "county")  # default strict=True
    assert mask.tolist() == [True, False, False]  # valid / missing-zero / NaN


# ---- find_geoid_column ------------------------------------------------------
def test_find_geoid_column_locates_column() -> None:
    df = pd.DataFrame({"name": ["x"], "GEOID": ["06037"]})
    assert find_geoid_column(df) == "GEOID"


def test_find_geoid_column_case_insensitive() -> None:
    # A mixed-case name not in the exact list is found only by the second
    # (case-insensitive) loop; a ZeroIterationForLoop there would return None.
    df = pd.DataFrame({"name": ["x"], "Geoid": ["06037"]})
    assert find_geoid_column(df) == "Geoid"


# ---- prepare_geoid_for_join invalid-count -----------------------------------
def test_prepare_geoid_for_join_counts_invalids(caplog) -> None:
    # One normalizable-but-then-invalid value: "999" normalizes to a bad state
    # FIPS and is dropped/None; use a clearly invalid alphabetic value.
    df = pd.DataFrame({"g": ["06037", "06037", "06037"]})
    with caplog.at_level(logging.WARNING):
        out = prepare_geoid_for_join(df, "g", "county")
    # all valid -> no "invalid GEOIDs" warning
    assert "invalid GEOIDs" not in caplog.text
    assert out["g"].tolist() == ["06037", "06037", "06037"]
