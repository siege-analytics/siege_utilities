"""Canonical TIGER year -> congress-number mapping (single source of truth).

Both ``siege_utilities.geo.spatial_data`` (heavy) and
``siege_utilities.config.census_registry`` (core-safe) need the mapping from a
data year to the Congress number Census publishes TIGER/Line congressional-
district files under. ``config`` must not import the heavy ``geo`` module (it
would break the core-only install), so #2215 previously kept a second copy of
the table in ``census_registry``. The two copies drifted (#2236). This module
has no dependency beyond the standard library, so both consumers import it and
there is exactly one table to keep correct.

Values are verified against the files Census actually publishes; the inline
comments record the non-obvious vintages (elected-vs-seated Congress,
pre-redistricting holds, the per-state cutover).
"""

from __future__ import annotations

from typing import Dict

__all__ = ["YEAR_TO_CONGRESS"]

YEAR_TO_CONGRESS: Dict[int, int] = {
    2010: 111,
    2011: 112,
    2012: 112,  # 113th elected Nov 2012 but TIGER 2012 still uses seated 112th
    2013: 113,  # 113th seated Jan 2013; direct URL confirmed 200
    2014: 114,
    2015: 114,
    2016: 115,
    2017: 115,
    2018: 116,
    2019: 116,
    2020: 116,  # pre-redistricting hold; 117th elected but old districts kept
    2021: 116,  # still pre-redistricting; cd117 entirely absent from TIGER
    2022: 118,  # post-redistricting; per-state files only (national = 404)
    2023: 118,
    2024: 119,
    2025: 119,
    2026: 120,  # TIGER2026/CD/tl_2026_<state>_cd120.zip
}
