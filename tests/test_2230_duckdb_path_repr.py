"""Regression test for #2230 (sub-item of #1699).

The UserProfile dataclass marks duckdb_path sensitive on the pydantic model; the
dataclass field should likewise not echo the path in its repr (matching its
sensitive siblings), while remaining a plain str in value and serialization.
"""

from dataclasses import asdict

from siege_utilities.config.user_config import UserProfile


def test_duckdb_path_is_not_echoed_in_repr():
    secret_path = "/mnt/secret/warehouse-7f3a.duckdb"
    profile = UserProfile(duckdb_path=secret_path)

    # repr must not leak the path (consistent with postgresql_connection etc.).
    assert secret_path not in repr(profile)

    # ...but it is still a plain str, readable and serialized normally.
    assert profile.duckdb_path == secret_path
    assert asdict(profile)["duckdb_path"] == secret_path
