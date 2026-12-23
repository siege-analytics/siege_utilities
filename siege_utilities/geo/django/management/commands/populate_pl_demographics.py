"""
Management command to populate DemographicSnapshot from PL 94-171 data.

Usage:
    python manage.py populate_pl_demographics --state CA --year 2020
    python manage.py populate_pl_demographics --state CA --year 2020 --geography tract
    python manage.py populate_pl_demographics --state CA --year 2020 --tables P1 P2 H1
"""

import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

__all__ = ['Command']

log = logging.getLogger(__name__)


class Command(BaseCommand):
    """Populate DemographicSnapshot records from PL 94-171 redistricting files."""

    help = "Load PL 94-171 redistricting data into DemographicSnapshot"

    GEOGRAPHY_CHOICES = ["state", "county", "tract", "block_group", "block"]

    def add_arguments(self, parser):
        parser.add_argument(
            "--state",
            type=str,
            required=True,
            help="State abbreviation, name, or FIPS code",
        )
        parser.add_argument(
            "--year",
            type=int,
            default=2020,
            help="Census year (2010 or 2020, default: 2020)",
        )
        parser.add_argument(
            "--geography",
            type=str,
            default="tract",
            choices=self.GEOGRAPHY_CHOICES,
            help="Geography level (default: tract)",
        )
        parser.add_argument(
            "--tables",
            nargs="+",
            default=None,
            help="PL tables to load (e.g., P1 P2 H1). Default: all.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=500,
            help="Bulk create batch size (default: 500)",
        )
        parser.add_argument(
            "--update",
            action="store_true",
            help="Update existing snapshots instead of skipping",
        )
        parser.add_argument(
            "--allow-partial",
            action="store_true",
            help=(
                "Report non-numeric count values as errors but still exit 0 "
                "when at least one record was created or updated. Without this "
                "flag, any non-numeric count makes the command exit non-zero."
            ),
        )

    def handle(self, *args, **options):
        from django.contrib.contenttypes.models import ContentType

        from siege_utilities.config.census_constants import normalize_state_identifier
        from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader
        from siege_utilities.geo.django.models.demographics import DemographicSnapshot
        from siege_utilities.geo.django.services._bulk import bulk_insert_counted

        state = options["state"]
        year = options["year"]
        geography = options["geography"]
        tables = options["tables"]
        batch_size = options["batch_size"]
        update_existing = options["update"]
        allow_partial = options.get("allow_partial", False)

        # Validate state
        try:
            state_fips = normalize_state_identifier(state)
        except ValueError as e:
            raise CommandError(str(e)) from e

        self.stdout.write(
            f"Loading PL 94-171 data: state={state_fips}, year={year}, "
            f"geography={geography}"
        )

        # Download and parse PL data
        downloader = PLFileDownloader()
        try:
            df = downloader.get_data(
                state=state_fips,
                year=year,
                geography=geography,
                tables=tables,
            )
        except (OSError, ValueError, TypeError, RuntimeError) as e:
            raise CommandError(f"Failed to download PL data: {e}") from e

        if df.empty:
            self.stdout.write(self.style.WARNING("No data returned."))
            return

        self.stdout.write(f"Downloaded {len(df)} rows, {len(df.columns)} columns")

        # Resolve target model content type based on geography
        model = self._resolve_model(geography)
        if model is None:
            raise CommandError(f"No Django model for geography: {geography}")

        ct = ContentType.objects.get_for_model(model)

        # Find the GEOID column
        geoid_col = None
        for candidate in ["GEOID", "geoid", "GEOID20", "GEOID10"]:
            if candidate in df.columns:
                geoid_col = candidate
                break
        if geoid_col is None:
            raise CommandError(
                f"No GEOID column found in PL data. Columns: {list(df.columns)}"
            )

        # Identify variable columns (exclude metadata columns)
        metadata_cols = {
            geoid_col, "SUMLEV", "STATE", "COUNTY", "TRACT", "BLOCK",
            "BLKGRP", "NAME", "STUSAB", "LOGRECNO", "FILEID", "CHAESSION",
        }
        var_cols = [c for c in df.columns if c not in metadata_cols and c == c.upper()]

        created = 0
        updated = 0
        skipped = 0
        # Non-numeric, non-empty count values that could not be parsed. Empty
        # and missing counts are NOT errors -- they keep their skip treatment
        # below. A populated value that fails float() is dropped from the row's
        # values (as before) but is now surfaced here instead of silently lost
        # (#1947).
        errors = []

        with transaction.atomic():
            to_create = []
            for _, row in df.iterrows():
                geoid = str(row[geoid_col])
                values = self._coerce_count_values(geoid, row, var_cols, errors)

                if not values:
                    skipped += 1
                    continue

                existing = DemographicSnapshot.objects.filter(
                    content_type=ct,
                    object_id=geoid,
                    dataset="dec_pl",
                    year=year,
                ).first()

                if existing:
                    if update_existing:
                        existing.values.update(values)
                        existing.save()
                        updated += 1
                    else:
                        skipped += 1
                else:
                    # Set total_population from P1_001N if available
                    total_pop = values.get("P1_001N")
                    to_create.append(
                        DemographicSnapshot(
                            content_type=ct,
                            object_id=geoid,
                            dataset="dec_pl",
                            year=year,
                            values=values,
                            total_population=int(total_pop) if total_pop is not None else None,
                        ).prepare_for_bulk()
                    )

            if to_create:
                for i in range(0, len(to_create), batch_size):
                    batch = to_create[i : i + batch_size]
                    # Count rows inserted, not rows offered (#1539)
                    created += bulk_insert_counted(
                        DemographicSnapshot.objects,
                        batch,
                        scope={
                            "content_type": ct,
                            "dataset": "dec_pl",
                            "year": year,
                            "object_id__in": [snap.object_id for snap in batch],
                        },
                    )

        self.stdout.write(
            f"Created={created}, updated={updated}, skipped={skipped}"
        )

        if errors:
            self.stdout.write(
                self.style.ERROR(f"Non-numeric count values: {len(errors)}")
            )
            for error in errors[:10]:
                self.stdout.write(self.style.ERROR(f"  {error}"))
            if len(errors) > 10:
                self.stdout.write(
                    self.style.ERROR(f"  ... and {len(errors) - 10} more")
                )
            if not allow_partial or (created + updated) == 0:
                raise CommandError(
                    f"PL demographics load found {len(errors)} non-numeric "
                    f"count value(s); re-run with --allow-partial to accept the "
                    f"partial load once the data source is corrected."
                )

        self.stdout.write(self.style.SUCCESS("Done."))

    @staticmethod
    def _coerce_count_values(geoid, row, var_cols, errors):
        """Coerce a row's PL count columns to floats.

        Empty and missing counts (``None``, ``""``, ``nan``) are skipped
        silently -- they are an expected part of PL files. A populated value
        that is not numeric is appended to *errors* (naming the GEOID, column
        and value) and omitted from the returned dict, instead of being
        silently dropped (#1947). Returns the ``{column: float}`` mapping.
        """
        values = {}
        for col in var_cols:
            val = row.get(col)
            if val is not None and val != "" and str(val) != "nan":
                try:
                    values[col] = float(val)
                except (ValueError, TypeError):
                    errors.append(f"{geoid} {col}={val!r}: not a numeric count")
        return values

    def _resolve_model(self, geography_level: str):
        """Resolve geography level to Django model."""
        from django.apps import apps

        level_to_model = {
            "state": "State",
            "county": "County",
            "tract": "Tract",
            "block_group": "BlockGroup",
            "block": "Block",
        }
        model_name = level_to_model.get(geography_level)
        if model_name is None:
            return None
        try:
            return apps.get_model("siege_geo", model_name)
        except LookupError as exc:
            log.warning("Could not resolve model: %s", exc)
            return None
