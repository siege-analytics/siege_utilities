"""Regression tests for #1947.

``populate_pl_demographics`` converted each PL count with ``float(val)`` inside
``except (ValueError, TypeError): pass``, so a non-numeric, non-empty count was
silently dropped -- and if every count in a row was dropped the row was merely
counted as ``skipped``, with no signal naming the bad value. These tests pin:

- the per-row coercion surfaces non-numeric counts (GEOID/column/value) while
  leaving empty/missing counts as silent, expected skips;
- the command exits non-zero (``CommandError``) when a non-numeric count is
  found, unless ``--allow-partial`` is given and at least one row was written.

Importing ``Command`` needs no GDAL (the GeoDjango imports live inside
``handle``), so the helper tests run everywhere; the end-to-end ``handle`` test
is skipped where GeoDjango/GDAL is unavailable.
"""

from unittest import mock

import pandas as pd
import pytest

from django.core.management.base import CommandError

from siege_utilities.geo.django.management.commands.populate_pl_demographics import (
    Command,
)

try:
    from django.contrib.gis.db import models as _gis_models  # noqa: F401
    _HAVE_GDAL = True
except Exception:  # pragma: no cover - env dependent
    _HAVE_GDAL = False


VAR_COLS = ["P1_001N", "P2_002N"]


def test_nonnumeric_count_is_reported_not_dropped():
    errors = []
    row = {"P1_001N": "100", "P2_002N": "not_a_number"}
    values = Command._coerce_count_values("06001", row, VAR_COLS, errors)
    assert values == {"P1_001N": 100.0}          # good value kept
    assert len(errors) == 1                        # bad value surfaced, not lost
    assert "06001" in errors[0]
    assert "P2_002N" in errors[0]
    assert "not_a_number" in errors[0]


@pytest.mark.parametrize("empty", [None, "", "nan", float("nan")])
def test_empty_and_missing_counts_are_silent_skips(empty):
    errors = []
    row = {"P1_001N": empty, "P2_002N": "5"}
    values = Command._coerce_count_values("06001", row, VAR_COLS, errors)
    assert values == {"P2_002N": 5.0}
    assert errors == []  # empty/missing are expected, never reported


@pytest.mark.skipif(not _HAVE_GDAL, reason="GeoDjango/GDAL not available")
@pytest.mark.parametrize(
    "allow_partial,expect_raise", [(False, True), (True, False)]
)
def test_handle_exit_code_on_nonnumeric_count(allow_partial, expect_raise):
    import contextlib

    df = pd.DataFrame([{"GEOID": "06001", "P1_001N": "100", "P2_002N": "abc"}])

    ds = mock.MagicMock()
    ds.objects.filter.return_value.first.return_value = None  # force new-row path
    ds.return_value.prepare_for_bulk.return_value = mock.MagicMock(object_id="06001")

    with mock.patch(
        "siege_utilities.geo.census_files.pl_downloader.PLFileDownloader"
    ) as dl, mock.patch(
        "django.contrib.contenttypes.models.ContentType"
    ), mock.patch(
        "siege_utilities.geo.django.models.demographics.DemographicSnapshot", ds
    ), mock.patch(
        "siege_utilities.geo.django.services._bulk.bulk_insert_counted",
        return_value=1,
    ), mock.patch(
        "siege_utilities.geo.django.management.commands."
        "populate_pl_demographics.transaction.atomic",
        contextlib.nullcontext,
    ), mock.patch.object(Command, "_resolve_model", return_value=mock.MagicMock()):
        dl.return_value.get_data.return_value = df

        cmd = Command()
        kwargs = dict(
            state="CA", year=2020, geography="tract", tables=None,
            batch_size=500, update=False, allow_partial=allow_partial,
        )
        if expect_raise:
            with pytest.raises(CommandError, match="non-numeric"):
                cmd.handle(**kwargs)
        else:
            cmd.handle(**kwargs)  # must not raise
