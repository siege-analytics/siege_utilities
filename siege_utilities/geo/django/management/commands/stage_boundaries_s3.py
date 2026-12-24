"""
Management command to stage TIGER boundaries on S3 for Spark broadcast joins.

Exports loaded boundary data to S3-compatible storage (MinIO/AWS) in
both Parquet (for Spark) and GeoJSON (for static map rendering) formats.

Credentials use the standard boto3 provider chain, including AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY and AWS_SESSION_TOKEN, shared profiles and IAM roles.
Set AWS_ENDPOINT_URL for S3-compatible storage, or override it with --endpoint-url.
Exports spool to temporary disk in batches of 500 rows before upload; allow
space for the complete output files in the system temporary directory.

Layout:
    s3://{bucket}/boundaries/tiger/{type}/{year}/data.parquet
    s3://{bucket}/boundaries/tiger/{type}/{year}/data.geojson
    s3://{bucket}/boundaries/tiger/{type}/{year}/_manifest.json

The two stable data.* keys cannot be overwritten atomically. Each publish
stages its payloads under a per-publish prefix, promotes them onto the stable
keys with server-side copies, and writes _manifest.json LAST as a single-PUT
commit marker. Readers that honor the manifest treat a publish as current only
when the manifest names its token and both stable objects carry that token, so
an interrupted publish is detectable instead of silently mixed. See
Command._publish for the full protocol.

Usage:
    python manage.py stage_boundaries_s3 --year 2020 --type county
    python manage.py stage_boundaries_s3 --year 2020 --type all --bucket boundaries
    python manage.py stage_boundaries_s3 --year 2020 --type tract --state 06
    python manage.py stage_boundaries_s3 --year 2020 --type county --format parquet
"""

import argparse
import hashlib
import json
import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

try:
    import boto3
    from botocore.exceptions import ClientError
except ImportError:
    boto3 = None
    ClientError = type('ClientError', (Exception,), {})

try:
    import geopandas as gpd
except ImportError:
    gpd = None

from siege_utilities.geo.django.models import (
    State, County, Tract, BlockGroup, Block, Place, ZCTA,
    CongressionalDistrict, StateLegislativeUpper, StateLegislativeLower,
    VTD,
)

__all__ = ['Command']

EXPORT_CHUNK_SIZE = 500

_REMOVED_CREDENTIAL_MESSAGES = {
    "access_key": "--access-key was removed; set AWS_ACCESS_KEY_ID or use a boto3 profile",
    "secret_key": "--secret-key was removed; set AWS_SECRET_ACCESS_KEY or use a boto3 profile",
}

_UNRECOGNIZED = "unrecognized arguments: "
_AMBIGUOUS = re.compile(r"^(ambiguous option: --[\w-]+)=.*( could match .*)$", re.S)

GEOGRAPHY_MODEL_MAP = {
    "state": State,
    "county": County,
    "tract": Tract,
    "blockgroup": BlockGroup,
    "block": Block,
    "place": Place,
    "zcta": ZCTA,
    "cd": CongressionalDistrict,
    "sldu": StateLegislativeUpper,
    "sldl": StateLegislativeLower,
    "vtd": VTD,
}


def _redact_parser_message(message):
    """Remove values from unrecognized, ambiguous, and equals-form options."""
    if message.startswith(_UNRECOGNIZED):
        names = [t.split("=", 1)[0] for t in message[len(_UNRECOGNIZED):].split() if t.startswith("--")]
        return _UNRECOGNIZED + " ".join(names) + " (values redacted)"
    message = _AMBIGUOUS.sub(r"\1=<redacted>\2", message)
    return re.sub(r"(--[\w-]+)=\S+", r"\1=<redacted>", message)


def _reject_access_key(value: str) -> None:
    raise argparse.ArgumentTypeError(_REMOVED_CREDENTIAL_MESSAGES["access_key"])


def _reject_secret_key(value: str) -> None:
    raise argparse.ArgumentTypeError(_REMOVED_CREDENTIAL_MESSAGES["secret_key"])


class Command(BaseCommand):
    """Export TIGER boundaries to S3 in Parquet and/or GeoJSON format."""

    help = "Stage TIGER boundaries on S3 for Spark broadcast joins"

    def create_parser(self, prog_name, subcommand, **kwargs):
        parser = super().create_parser(prog_name, subcommand, **kwargs)
        base_error = parser.error

        def redacted_error(message):
            # Ambiguous/unknown options bypass the credential type callables.
            base_error(_redact_parser_message(message))

        parser.error = redacted_error
        return parser

    def add_arguments(self, parser):
        # Recognize legacy flags so argparse never echoes their values on error.
        parser.add_argument(
            "--access-key", type=_reject_access_key, help=argparse.SUPPRESS,
        )
        parser.add_argument(
            "--secret-key", type=_reject_secret_key, help=argparse.SUPPRESS,
        )
        parser.add_argument(
            "--year",
            type=int,
            required=True,
            help="Vintage year of boundaries to export",
        )
        parser.add_argument(
            "--type",
            type=str,
            required=True,
            choices=list(GEOGRAPHY_MODEL_MAP.keys()) + ["all"],
            help="Geography type to export",
        )
        parser.add_argument(
            "--state",
            type=str,
            default=None,
            help="State FIPS code filter (for tract, blockgroup, block)",
        )
        parser.add_argument(
            "--bucket",
            type=str,
            default="boundaries",
            help="S3 bucket name (default: boundaries)",
        )
        parser.add_argument(
            "--endpoint-url",
            type=str,
            default=None,
            help="Optional S3 endpoint override (otherwise AWS_ENDPOINT_URL or boto3 default)",
        )
        parser.add_argument(
            "--format",
            type=str,
            choices=["parquet", "geojson", "both"],
            default="both",
            help="Output format (default: both)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print what would be uploaded without actually uploading",
        )

    def handle(self, *args, **options):
        # call_command keyword options bypass argparse's type conversion.
        for name, message in _REMOVED_CREDENTIAL_MESSAGES.items():
            if options.get(name) is not None:
                raise CommandError(message)

        if boto3 is None:
            raise CommandError(
                "boto3 is required. Install with: pip install siege_utilities[s3]"
            )
        if gpd is None:
            raise CommandError(
                "geopandas is required. Install with: pip install siege_utilities[geo]"
            )

        year = options["year"]
        geo_type = options["type"]
        bucket = options["bucket"]
        output_format = options["format"]
        dry_run = options["dry_run"]

        # boto3's supported floor predates AWS_ENDPOINT_URL support. Resolve
        # configured endpoints here so an older SDK cannot silently send a
        # MinIO-targeted export to the default AWS S3 endpoint instead.
        endpoint_url = options["endpoint_url"]
        if endpoint_url is None and os.environ.get(
            "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS", ""
        ).lower() != "true":
            endpoint_url = (
                os.environ.get("AWS_ENDPOINT_URL_S3")
                or os.environ.get("AWS_ENDPOINT_URL")
            )
        s3 = boto3.client("s3", endpoint_url=endpoint_url)

        # Ensure bucket exists
        if not dry_run:
            self._ensure_bucket(s3, bucket)

        types_to_export = (
            list(GEOGRAPHY_MODEL_MAP.keys()) if geo_type == "all"
            else [geo_type]
        )

        for gtype in types_to_export:
            self._export_type(
                s3, bucket, gtype, year,
                state_fips=options["state"],
                output_format=output_format,
                dry_run=dry_run,
            )

    def _ensure_bucket(self, s3, bucket: str):
        try:
            s3.head_bucket(Bucket=bucket)
        except ClientError:
            self.stdout.write(f"Creating bucket: {bucket}")
            s3.create_bucket(Bucket=bucket)

    def _export_type(self, s3, bucket, geo_type, year, state_fips=None,
                     output_format="both", dry_run=False):
        model = GEOGRAPHY_MODEL_MAP[geo_type]
        qs = model.objects.filter(vintage_year=year)

        if state_fips:
            qs = qs.filter(state_fips=state_fips)

        count = qs.count()
        if count == 0:
            self.stdout.write(
                self.style.WARNING(f"  {geo_type}/{year}: no records found, skipping")
            )
            return

        self.stdout.write(f"  {geo_type}/{year}: {count} records")

        prefix = f"boundaries/tiger/{geo_type}/{year}"
        if state_fips:
            prefix += f"/{state_fips}"

        if dry_run:
            if output_format in ("parquet", "both"):
                self.stdout.write(f"    [DRY RUN] Would upload s3://{bucket}/{prefix}/data.parquet")
            if output_format in ("geojson", "both"):
                self.stdout.write(f"    [DRY RUN] Would upload s3://{bucket}/{prefix}/data.geojson")
            return

        with tempfile.TemporaryDirectory(prefix="stage-boundaries-") as directory:
            parquet_path = (
                Path(directory) / "data.parquet"
                if output_format in ("parquet", "both") else None
            )
            geojson_path = (
                Path(directory) / "data.geojson"
                if output_format in ("geojson", "both") else None
            )
            self._write_exports(qs, parquet_path, geojson_path)
            exports = []
            for path in (parquet_path, geojson_path):
                if path is None:
                    continue
                content_type = (
                    "application/geo+json" if path == geojson_path else None
                )
                exports.append((path, path.name, content_type))
            self._publish(s3, bucket, prefix, exports)

    def _publish(self, s3, bucket, prefix, exports):
        """Commit multi-format exports without a partial-overwrite window (#1657).

        Two stable S3 keys cannot be overwritten atomically, so a failed second
        upload must never leave consumers reading a half-updated Parquet/GeoJSON
        pair. The commit protocol:

          1. Upload every payload under a per-publish staging prefix. The slow,
             failure-prone uploads land here, so a mid-staging failure (expired
             credentials, network loss, service error) leaves the stable keys --
             and therefore the previous complete publish -- untouched.
          2. Promote the staged objects onto the stable keys with fast
             server-side copies, stamping each with the shared publish token.
          3. Write _manifest.json LAST: a single PUT is the atomic commit point.
             A reader that honors the manifest treats a publish as current only
             when the manifest names this token and both stable objects carry
             it, so an interruption during promotion is detectable rather than a
             silently mixed version.
          4. Delete the staging objects (best effort; orphans are inert).

        The stable data.parquet/data.geojson keys are preserved for existing
        readers; _manifest.json is the migration path to fully atomic reads. We
        deliberately do NOT roll back a promoted key on failure -- it may have
        replaced a valid prior version -- and rely on the unwritten manifest to
        mark the publish incomplete. ``exports`` is an iterable of
        ``(local_path, object_name, content_type_or_None)``.
        """
        exports = list(exports)
        token = self._publish_token(path for path, _, _ in exports)
        staging_prefix = f"{prefix}/_staging/{token}"

        # Phase 1: stage every payload before any stable key is touched.
        staged = []
        try:
            for path, name, content_type in exports:
                staging_key = f"{staging_prefix}/{name}"
                extra_args = {"ContentType": content_type} if content_type else {}
                s3.upload_file(str(path), bucket, staging_key, ExtraArgs=extra_args)
                staged.append((staging_key, name, content_type))
        except Exception:
            # The stable keys are still the previous complete publish; drop the
            # partial staging payload and propagate.
            self._delete_staging(s3, bucket, [key for key, _, _ in staged])
            raise

        # Phase 2: promote staged objects onto the stable keys.
        promoted = []
        for staging_key, name, content_type in staged:
            stable_key = f"{prefix}/{name}"
            copy_kwargs = {
                "Bucket": bucket,
                "Key": stable_key,
                "CopySource": {"Bucket": bucket, "Key": staging_key},
                "MetadataDirective": "REPLACE",
                "Metadata": {"siege-publish-token": token},
            }
            if content_type:
                copy_kwargs["ContentType"] = content_type
            s3.copy_object(**copy_kwargs)
            promoted.append((stable_key, name, content_type))

        # Phase 3: the manifest PUT is the atomic commit marker, written last.
        manifest = {
            "schema": "siege.boundaries.publish-manifest/v1",
            "prefix": prefix,
            "publish_token": token,
            "complete": True,
            "formats": {
                name: {"key": stable_key, "content_type": content_type}
                for stable_key, name, content_type in promoted
            },
        }
        s3.put_object(
            Bucket=bucket,
            Key=f"{prefix}/_manifest.json",
            Body=json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8"),
            ContentType="application/json",
        )

        # Only now, with the publish committed, report success.
        for stable_key, _, _ in promoted:
            self.stdout.write(self.style.SUCCESS(f"    Uploaded s3://{bucket}/{stable_key}"))

        # Phase 4: best-effort staging cleanup; never fail a committed publish.
        self._delete_staging(s3, bucket, [key for key, _, _ in staged])

    @staticmethod
    def _publish_token(paths):
        """A deterministic content hash so re-publishing identical data is idempotent."""
        digest = hashlib.sha256()
        for path in paths:
            digest.update(Path(path).read_bytes())
        return digest.hexdigest()[:16]

    def _delete_staging(self, s3, bucket, keys):
        for key in keys:
            try:
                s3.delete_object(Bucket=bucket, Key=key)
            except ClientError:
                # Staging orphans are inert and a stable key is never deleted
                # here; a committed publish must not fail on cleanup.
                pass

    def _iter_gdf_chunks(self, qs):
        """Yield EPSG:4326 frames without retaining the full queryset or export."""
        from shapely import wkt

        records = []
        offset = 0
        for obj in qs.iterator(chunk_size=EXPORT_CHUNK_SIZE):
            records.append({
                "feature_id": obj.feature_id,
                "name": obj.name,
                "vintage_year": obj.vintage_year,
                "geoid": obj.geoid,
                "state_fips": obj.state_fips,
                "geometry": wkt.loads(obj.geometry.wkt) if obj.geometry else None,
            })
            if len(records) == EXPORT_CHUNK_SIZE:
                yield gpd.GeoDataFrame(
                    records, geometry="geometry", crs="EPSG:4326",
                    index=range(offset, offset + len(records)),
                )
                offset += len(records)
                records = []

        if records:
            yield gpd.GeoDataFrame(
                records, geometry="geometry", crs="EPSG:4326",
                index=range(offset, offset + len(records)),
            )

    def _write_exports(self, qs, parquet_path, geojson_path):
        """Stream batches into one GeoParquet file and one GeoJSON collection."""
        if parquet_path is not None:
            try:
                import pyarrow as pa
                import pyarrow.parquet as pq
            except ImportError as exc:
                raise CommandError(
                    "pyarrow is required for Parquet. "
                    "Install with: pip install siege_utilities[data]"
                ) from exc

            # Fixed model field types also handle an all-null geometry batch.
            schema = pa.schema([
                ("feature_id", pa.string()),
                ("name", pa.string()),
                ("vintage_year", pa.int64()),
                ("geoid", pa.string()),
                ("state_fips", pa.string()),
                ("geometry", pa.binary()),
            ])

        with ExitStack() as stack:
            geojson = None
            first_feature = True
            if geojson_path is not None:
                geojson = stack.enter_context(geojson_path.open("w", encoding="utf-8"))
                geojson.write('{"type": "FeatureCollection", "features": [')

            writer = None
            for gdf in self._iter_gdf_chunks(qs):
                if parquet_path is not None:
                    table = pa.Table.from_pandas(
                        gdf.to_wkb(), schema=schema, preserve_index=False,
                    )
                    if writer is None:
                        # A chunk's bbox/types cannot describe the entire file.
                        # GeoParquet permits omitted bbox and unknown types ([]).
                        metadata = {
                            "version": "1.0.0",
                            "primary_column": "geometry",
                            "columns": {"geometry": {
                                "encoding": "WKB",
                                "crs": gdf.crs.to_json_dict(),
                                "geometry_types": [],
                            }},
                        }
                        schema = table.schema.with_metadata({
                            **(table.schema.metadata or {}),
                            b"geo": json.dumps(metadata).encode("utf-8"),
                        })
                        parquet = stack.enter_context(parquet_path.open("wb"))
                        writer = stack.enter_context(pq.ParquetWriter(parquet, schema))
                    writer.write_table(table)

                if geojson is not None:
                    for feature in gdf.iterfeatures():
                        if not first_feature:
                            geojson.write(", ")
                        json.dump(feature, geojson)
                        first_feature = False

            if geojson is not None:
                geojson.write("]}")
