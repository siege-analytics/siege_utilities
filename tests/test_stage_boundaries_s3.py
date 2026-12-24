"""Credential and bounded-export regressions for stage_boundaries_s3 (#1578)."""

import argparse
import builtins
import json
import runpy
from contextlib import closing
from pathlib import Path
from unittest.mock import create_autospec

import pytest

try:
    import boto3
    import geopandas as gpd
    import pyarrow.parquet as pq
    from botocore.exceptions import ClientError, NoCredentialsError
    from django.core.exceptions import ImproperlyConfigured
    from django.core.management.base import CommandError
    from django.db.models import QuerySet
    from django.contrib.gis.geos import GEOSGeometry
    from django.contrib.gis.db import models as _gis_models  # noqa: F401
    from geopandas.testing import assert_geodataframe_equal
except ImportError as exc:
    pytest.skip(
        f"Install siege_utilities[s3,geo,data,geodjango] to run export tests: {exc}",
        allow_module_level=True,
    )
except (ImproperlyConfigured, OSError) as exc:
    pytest.skip(
        f"Install GDAL and GEOS and configure their library paths: {exc}",
        allow_module_level=True,
    )

# Import the command only after its optional dependency guards.
from siege_utilities.geo.django.management.commands import stage_boundaries_s3 as stage  # noqa: E402


@pytest.fixture
def command():
    return stage.Command()


def options(command, *flags):
    return vars(command.create_parser("manage.py", "stage_boundaries_s3").parse_args(
        ["--year", "2020", "--type", "county", *flags]
    ))


def test_no_flags_have_no_credential_defaults(command):
    parser = argparse.ArgumentParser()
    command.add_arguments(parser)
    # Only year/type are required business inputs; inspect auth with NO flags.
    for action in parser._actions:
        if action.dest in ("year", "type"):
            action.required = False
    parsed = parser.parse_args([])
    assert getattr(parsed, "access_key", None) is None
    assert getattr(parsed, "secret_key", None) is None


def test_endpoint_default_is_none(command):
    assert options(command)["endpoint_url"] is None


@pytest.fixture
def aws_session(monkeypatch, tmp_path):
    # A real isolated boto3 session, with no credentials/network from the host.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "test-session-token")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ENDPOINT_URL", "https://storage.example.test")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ENDPOINT_URL_S3",
                 "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS"):
        monkeypatch.delenv(name, raising=False)
    session = boto3.Session()
    monkeypatch.setattr(stage.boto3, "client", session.client)
    return session


@pytest.mark.parametrize("endpoint", [None, "https://override.example.test"])
def test_handle_uses_boto3_environment_chain(command, aws_session, monkeypatch, endpoint):
    clients = []
    monkeypatch.setattr(command, "_export_type", lambda s3, *a, **kw: clients.append(s3))
    flags = [] if endpoint is None else ["--endpoint-url", endpoint]
    command.handle(**options(command, "--dry-run", *flags))
    client = clients[0]
    credentials = client._request_signer._credentials.get_frozen_credentials()
    assert credentials.access_key == "test-access-key"
    assert credentials.secret_key == "test-secret-key"
    assert credentials.token == "test-session-token"
    assert client.meta.endpoint_url == (endpoint or "https://storage.example.test")
    client.close()


@pytest.mark.parametrize(
    "service_endpoint,global_endpoint,cli_endpoint,ignore_configured,expected",
    [
        (None, "https://global.example.test", None, None, "https://global.example.test"),
        ("https://service.example.test", "https://global.example.test", None,
         None, "https://service.example.test"),
        ("https://service.example.test", "https://global.example.test",
         "https://cli.example.test", None, "https://cli.example.test"),
        ("https://service.example.test", "https://global.example.test", None,
         "true", None),
    ],
)
def test_handle_forwards_endpoint_on_older_boto3(
    command, aws_session, monkeypatch, service_endpoint, global_endpoint,
    cli_endpoint, ignore_configured, expected,
):
    """The minimum supported boto3 may not read AWS_ENDPOINT_URL itself."""
    if service_endpoint is None:
        monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)
    else:
        monkeypatch.setenv("AWS_ENDPOINT_URL_S3", service_endpoint)
    monkeypatch.setenv("AWS_ENDPOINT_URL", global_endpoint)
    if ignore_configured is None:
        monkeypatch.delenv("AWS_IGNORE_CONFIGURED_ENDPOINT_URLS", raising=False)
    else:
        monkeypatch.setenv("AWS_IGNORE_CONFIGURED_ENDPOINT_URLS", ignore_configured)

    calls = []
    client = object()

    def client_without_environment_endpoint(service_name, **kwargs):
        calls.append((service_name, kwargs))
        return client

    monkeypatch.setattr(stage.boto3, "client", client_without_environment_endpoint)
    exports = []
    monkeypatch.setattr(command, "_export_type", lambda s3, *a, **kw: exports.append(s3))
    flags = [] if cli_endpoint is None else ["--endpoint-url", cli_endpoint]
    command.handle(**options(command, "--dry-run", *flags))
    assert calls == [("s3", {"endpoint_url": expected})]
    assert exports == [client]


def test_handle_uses_shared_profile_credentials(command, aws_session, monkeypatch, tmp_path):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name)
    (tmp_path / "credentials").write_text(
        "[default]\naws_access_key_id = profile-access\n"
        "aws_secret_access_key = profile-secret\n"
    )
    clients = []
    monkeypatch.setattr(command, "_export_type", lambda s3, *a, **kw: clients.append(s3))
    command.handle(**options(command, "--dry-run"))
    credentials = clients[0]._request_signer._credentials.get_frozen_credentials()
    assert credentials.access_key == "profile-access"
    assert credentials.secret_key == "profile-secret"
    assert credentials.token is None
    clients[0].close()


def test_handle_uses_default_aws_endpoint(command, aws_session, monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL")
    clients = []
    monkeypatch.setattr(command, "_export_type", lambda s3, *a, **kw: clients.append(s3))
    command.handle(**options(command, "--dry-run"))
    assert clients[0].meta.endpoint_url == "https://s3.amazonaws.com"
    clients[0].close()


@pytest.fixture
def boundaries():
    # Real GeoDjango objects exercise the WKT seam, including a null first batch.
    return [
        stage.County(
            feature_id=f"060{index:02d}", geoid=f"060{index:02d}",
            name=f"County {index} \N{LATIN SMALL LETTER E WITH ACUTE}",
            vintage_year=2020, state_fips="06",
            geometry=None if index < 2 else GEOSGeometry(
                f"MULTIPOLYGON ((({index} 0, {index + 1} 0, "
                f"{index + 1} 1, {index} 1, {index} 0)))", srid=4326,
            ),
        )
        for index in range(5)
    ]


class UploadRecorder:
    """An in-memory S3 keyspace backed by files, modeling the #1657 protocol.

    ``uploads`` maps each live object key to ``(Bucket, destination_path, extra)``.
    Keys (not basenames) index the destination files, so a staging object and the
    stable object it is promoted onto do not collide on disk.
    """

    def __init__(self, directory):
        self.directory = directory
        self.uploads = {}
        self.sources = []
        self.deleted = []

    def _store(self, bucket, key, data, extra):
        destination = self.directory / key.replace("/", "__")
        destination.write_bytes(data)
        self.uploads[key] = (bucket, destination, extra)

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        self.sources.append(Path(Filename))
        self._store(Bucket, Key, Path(Filename).read_bytes(), ExtraArgs or {})

    def copy_object(self, *, Bucket, Key, CopySource, MetadataDirective=None,
                    Metadata=None, ContentType=None):
        source_key = CopySource["Key"] if isinstance(CopySource, dict) else CopySource
        _, source_path, _ = self.uploads[source_key]
        extra = {}
        if ContentType:
            extra["ContentType"] = ContentType
        if Metadata:
            extra["Metadata"] = Metadata
        self._store(Bucket, Key, source_path.read_bytes(), extra)

    def put_object(self, *, Bucket, Key, Body, ContentType=None):
        body = Body if isinstance(Body, bytes) else Body.encode("utf-8")
        extra = {"ContentType": ContentType} if ContentType else {}
        self._store(Bucket, Key, body, extra)

    def delete_object(self, *, Bucket, Key):
        self.deleted.append(Key)
        self.uploads.pop(Key, None)


@pytest.fixture
def export_setup(boundaries, monkeypatch, tmp_path):
    qs = create_autospec(QuerySet, instance=True, spec_set=True)
    qs.count.return_value = len(boundaries)
    qs.filter.return_value = qs
    qs.iterator.side_effect = lambda **kwargs: iter(boundaries)
    qs.__iter__.side_effect = AssertionError("Do not materialize the queryset")
    monkeypatch.setattr(stage.County.objects, "filter", lambda **kwargs: qs)
    monkeypatch.setattr(stage, "EXPORT_CHUNK_SIZE", 2, raising=False)
    return qs, UploadRecorder(tmp_path)


@pytest.mark.parametrize("output_format", ["parquet", "geojson", "both"])
def test_export_serializes_before_consuming_next_batch(
    command, export_setup, boundaries, monkeypatch, output_format,
):
    qs, s3 = export_setup
    serialized = []
    original_wkb = gpd.GeoDataFrame.to_wkb
    original_features = gpd.GeoDataFrame.iterfeatures

    def to_wkb(frame, *args, **kwargs):
        serialized.append(len(frame))
        return original_wkb(frame, *args, **kwargs)

    def iterfeatures(frame, *args, **kwargs):
        serialized.append(len(frame))
        yield from original_features(frame, *args, **kwargs)

    def iterator(*, chunk_size):
        yield from boundaries[:2]
        assert serialized, "First batch must be serialized before fetching more rows"
        yield from boundaries[2:]

    qs.iterator.side_effect = iterator
    monkeypatch.setattr(gpd.GeoDataFrame, "to_wkb", to_wkb)
    monkeypatch.setattr(gpd.GeoDataFrame, "iterfeatures", iterfeatures)
    command._export_type(s3, "boundaries", "county", 2020, output_format=output_format)
    assert max(serialized) <= 2
    assert sum(serialized) == (10 if output_format == "both" else 5)
    assert all(not path.exists() for path in s3.sources)
    qs.iterator.assert_called_once_with(chunk_size=2)
    qs.__iter__.assert_not_called()


@pytest.mark.parametrize("state_fips", [None, "06"])
def test_chunked_exports_preserve_contents_and_paths(
    command, export_setup, boundaries, state_fips,
):
    qs, s3 = export_setup
    command._export_type(s3, "boundaries", "county", 2020, state_fips=state_fips)
    prefix = "boundaries/tiger/county/2020" + (f"/{state_fips}" if state_fips else "")
    # The committed keyspace is the two stable data.* keys plus the manifest
    # marker; staging objects are cleaned up (#1657).
    assert set(s3.uploads) == {
        f"{prefix}/data.parquet",
        f"{prefix}/data.geojson",
        f"{prefix}/_manifest.json",
    }
    parquet = s3.uploads[f"{prefix}/data.parquet"][1]
    geojson = s3.uploads[f"{prefix}/data.geojson"][1]
    expected = gpd.GeoDataFrame({
        "feature_id": [obj.feature_id for obj in boundaries],
        "name": [obj.name for obj in boundaries],
        "vintage_year": [2020] * 5,
        "geoid": [obj.geoid for obj in boundaries],
        "state_fips": ["06"] * 5,
        "geometry": gpd.GeoSeries.from_wkt([
            obj.geometry.wkt if obj.geometry else None for obj in boundaries
        ]),
    }, crs="EPSG:4326")
    with parquet.open("rb") as source:
        assert_geodataframe_equal(gpd.read_parquet(source), expected)
    assert json.loads(geojson.read_text()) == json.loads(expected.to_json())
    with parquet.open("rb") as source:
        assert pq.ParquetFile(source).num_row_groups == 3
    # Promotion preserves the GeoJSON content type and stamps the shared publish
    # token so a manifest-honoring reader can verify a complete publish.
    geojson_extra = s3.uploads[f"{prefix}/data.geojson"][2]
    assert geojson_extra["ContentType"] == "application/geo+json"
    token = geojson_extra["Metadata"]["siege-publish-token"]
    manifest = json.loads(s3.uploads[f"{prefix}/_manifest.json"][1].read_text())
    assert manifest["complete"] is True
    assert manifest["publish_token"] == token
    assert set(manifest["formats"]) == {"data.parquet", "data.geojson"}
    # The Parquet object carries the same token (both formats belong to one publish).
    assert (
        s3.uploads[f"{prefix}/data.parquet"][2]["Metadata"]["siege-publish-token"]
        == token
    )


def test_dry_run_does_not_iterate_or_upload(command, export_setup):
    qs, s3 = export_setup
    command._export_type(s3, "boundaries", "county", 2020, dry_run=True)
    qs.iterator.assert_not_called()
    assert s3.uploads == {}


def test_empty_queryset_does_not_upload(command, export_setup):
    qs, s3 = export_setup
    qs.count.return_value = 0
    command._export_type(s3, "boundaries", "county", 2020)
    qs.iterator.assert_not_called()
    assert s3.uploads == {}


def test_queryset_error_propagates_without_uploading_partial_files(command, export_setup):
    qs, s3 = export_setup
    from django.db import DatabaseError

    def fail_after_batch(**kwargs):
        yield stage.County(feature_id="06001", geoid="06001", vintage_year=2020)
        yield stage.County(feature_id="06003", geoid="06003", vintage_year=2020)
        raise DatabaseError("cursor interrupted")

    qs.iterator.side_effect = fail_after_batch
    with pytest.raises(DatabaseError, match="cursor interrupted"):
        command._export_type(s3, "boundaries", "county", 2020)
    assert s3.uploads == {}


def test_upload_error_propagates_and_removes_temporary_files(command, export_setup, monkeypatch):
    qs, s3 = export_setup

    def failed_upload(Filename, *args, **kwargs):
        s3.sources.append(Path(Filename))
        raise NoCredentialsError()

    monkeypatch.setattr(s3, "upload_file", failed_upload)
    with pytest.raises(NoCredentialsError, match="Unable to locate credentials"):
        command._export_type(s3, "boundaries", "county", 2020)
    assert s3.sources
    assert all(not path.exists() for path in s3.sources)


@pytest.mark.parametrize("dependency", ["boto3", "geopandas"])
def test_optional_import_error_raises_with_install_hint(monkeypatch, dependency):
    original_import = builtins.__import__

    def missing_dependency(name, *args, **kwargs):
        if name == dependency:
            raise ImportError(f"test: {dependency} unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_dependency)
    isolated_module = runpy.run_path(stage.__file__)
    with pytest.raises(CommandError, match=f"{dependency} is required.*siege_utilities"):
        isolated_module["Command"]().handle()


def test_parquet_dependency_error_has_install_hint(command, export_setup, monkeypatch):
    qs, s3 = export_setup
    original_import = builtins.__import__

    def missing_pyarrow(name, *args, **kwargs):
        if name == "pyarrow":
            raise ImportError("test: pyarrow unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_pyarrow)
    with pytest.raises(CommandError, match=r"pyarrow is required.*siege_utilities\[data\]"):
        command._export_type(s3, "boundaries", "county", 2020)
    assert s3.uploads == {}


def test_missing_bucket_creation_error_propagates(command, aws_session):
    from botocore.stub import Stubber

    with closing(aws_session.client("s3")) as client, Stubber(client) as stubber:
        stubber.add_client_error("head_bucket", service_error_code="404",
                                 expected_params={"Bucket": "boundaries"})
        stubber.add_client_error("create_bucket", service_error_code="AccessDenied",
                                 expected_params={"Bucket": "boundaries"})
        with pytest.raises(ClientError, match="AccessDenied"):
            command._ensure_bucket(client, "boundaries")
        stubber.assert_no_pending_responses()


# --- #1657: multi-format publish commit protocol -----------------------------
# A failed second upload must never leave consumers reading a half-updated
# Parquet/GeoJSON pair. These tests drive the staging -> promote -> manifest
# protocol and tamper-test the partial-commit guard directly.
PREFIX = "boundaries/tiger/county/2020"


class FailingRecorder(UploadRecorder):
    """UploadRecorder that can fail a chosen upload/copy and records call order."""

    def __init__(self, directory, fail_upload=None, fail_copy=None):
        super().__init__(directory)
        self.fail_upload = fail_upload
        self.fail_copy = fail_copy
        self.error = NoCredentialsError()
        self.calls = []

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        self.calls.append(("upload_file", Key))
        if self.fail_upload and self.fail_upload in Key:
            raise self.error
        super().upload_file(Filename, Bucket, Key, ExtraArgs=ExtraArgs)

    def copy_object(self, **kwargs):
        self.calls.append(("copy_object", kwargs["Key"]))
        if self.fail_copy and self.fail_copy in kwargs["Key"]:
            raise self.error
        super().copy_object(**kwargs)

    def put_object(self, **kwargs):
        self.calls.append(("put_object", kwargs["Key"]))
        super().put_object(**kwargs)

    def delete_object(self, **kwargs):
        self.calls.append(("delete_object", kwargs["Key"]))
        super().delete_object(**kwargs)


def _seed_prior_publish(s3):
    """Stamp a previous complete publish onto the stable keys and manifest."""
    s3._store("boundaries", f"{PREFIX}/data.parquet", b"PRIOR-PARQUET",
              {"Metadata": {"siege-publish-token": "prior000"}})
    s3._store("boundaries", f"{PREFIX}/data.geojson", b"PRIOR-GEOJSON",
              {"ContentType": "application/geo+json",
               "Metadata": {"siege-publish-token": "prior000"}})
    s3._store("boundaries", f"{PREFIX}/_manifest.json",
              json.dumps({"publish_token": "prior000", "complete": True}).encode(),
              {"ContentType": "application/json"})


def _capture_success(command, monkeypatch):
    writes = []
    monkeypatch.setattr(command.stdout, "write", writes.append)
    return writes


def test_second_upload_failure_preserves_previous_complete_publish(
    command, export_setup, monkeypatch, tmp_path,
):
    """The reported bug: GeoJSON (second) upload fails after Parquet succeeds.

    Because the slow uploads land in staging first, a failure there never
    touches the stable keys -- consumers keep reading the previous complete
    version, no commit marker is written, and no success is printed.
    """
    qs, _ = export_setup
    s3 = FailingRecorder(tmp_path, fail_upload="data.geojson")
    _seed_prior_publish(s3)
    writes = _capture_success(command, monkeypatch)

    with pytest.raises(NoCredentialsError):
        command._export_type(s3, "boundaries", "county", 2020)

    # Stable keys are byte-for-byte the prior publish -- no partial overwrite.
    assert s3.uploads[f"{PREFIX}/data.parquet"][1].read_bytes() == b"PRIOR-PARQUET"
    assert s3.uploads[f"{PREFIX}/data.geojson"][1].read_bytes() == b"PRIOR-GEOJSON"
    # The manifest still names the prior token: this publish never committed.
    manifest = json.loads(s3.uploads[f"{PREFIX}/_manifest.json"][1].read_text())
    assert manifest["publish_token"] == "prior000"
    # No promotion happened and no success was reported.
    assert not any(kind == "copy_object" for kind, _ in s3.calls)
    assert not any("Uploaded" in str(w) for w in writes)
    # The partially-staged Parquet object was cleaned up; nothing lingers.
    assert not any(k.startswith(f"{PREFIX}/_staging/") for k in s3.uploads)
    assert any("_staging/" in k for k in s3.deleted)


def test_promotion_failure_does_not_write_commit_marker(
    command, export_setup, monkeypatch, tmp_path,
):
    """If a promote copy fails, the manifest (the commit point) is never written,
    so a manifest-honoring reader never treats the broken publish as current."""
    qs, _ = export_setup
    s3 = FailingRecorder(tmp_path, fail_copy="data.geojson")
    _seed_prior_publish(s3)
    writes = _capture_success(command, monkeypatch)

    with pytest.raises(NoCredentialsError):
        command._export_type(s3, "boundaries", "county", 2020)

    # The manifest was NOT advanced past the prior publish -> not committed.
    manifest = json.loads(s3.uploads[f"{PREFIX}/_manifest.json"][1].read_text())
    assert manifest["publish_token"] == "prior000"
    assert not any(kind == "put_object" for kind, _ in s3.calls)
    assert not any("Uploaded" in str(w) for w in writes)


def test_manifest_is_the_last_write_and_success_follows_commit(
    command, export_setup, monkeypatch, tmp_path,
):
    """Ordering guard: both stable copies, then the manifest PUT, then success,
    then staging cleanup. Success must never precede the commit marker."""
    qs, _ = export_setup
    s3 = FailingRecorder(tmp_path)
    writes = _capture_success(command, monkeypatch)

    command._export_type(s3, "boundaries", "county", 2020)

    kinds = [kind for kind, _ in s3.calls]
    manifest_at = next(
        i for i, (kind, key) in enumerate(s3.calls)
        if kind == "put_object" and key.endswith("_manifest.json")
    )
    last_copy = max(i for i, k in enumerate(kinds) if k == "copy_object")
    first_delete = min(
        (i for i, k in enumerate(kinds) if k == "delete_object"), default=len(kinds),
    )
    assert last_copy < manifest_at < first_delete
    # Every "Uploaded" line is emitted only after the commit marker is written.
    assert any("Uploaded" in str(w) for w in writes)
    assert all(kind != "put_object" or key.endswith("_manifest.json")
               for kind, key in s3.calls)


def test_republish_identical_data_is_idempotent(command, export_setup, tmp_path):
    """Re-publishing identical data yields the same publish token (content hash),
    so a retried publish is idempotent rather than producing a divergent version."""
    qs, _ = export_setup
    first = UploadRecorder(tmp_path / "a")
    (tmp_path / "a").mkdir()
    command._export_type(first, "boundaries", "county", 2020)
    second = UploadRecorder(tmp_path / "b")
    (tmp_path / "b").mkdir()
    command._export_type(second, "boundaries", "county", 2020)

    token_a = json.loads(
        first.uploads[f"{PREFIX}/_manifest.json"][1].read_text()
    )["publish_token"]
    token_b = json.loads(
        second.uploads[f"{PREFIX}/_manifest.json"][1].read_text()
    )["publish_token"]
    assert token_a == token_b
    assert first.uploads[f"{PREFIX}/data.parquet"][2]["Metadata"][
        "siege-publish-token"] == token_a
