"""Regression tests for #1596 — HDFSConfig env vars clobber explicit args.

__post_init__ applied SPARK_MASTER / SPARK_*_MEMORY / YARN_QUEUE
unconditionally, overriding values the caller passed to the constructor or a
factory. The headline symptom: create_yarn_config(...) sets master='yarn', but
a dev/CI box with SPARK_MASTER=local[*] silently flipped it back to local.

Correct precedence: explicit argument > environment variable > default.
Environment fallback (when the caller does NOT set the field) must still work.
"""
import os
from unittest.mock import patch

from siege_utilities.distributed.hdfs_config import HDFSConfig, create_yarn_config


def test_create_yarn_config_master_survives_env():
    with patch.dict(os.environ, {"SPARK_MASTER": "local[*]"}, clear=False):
        config = create_yarn_config("/data/x")
    assert config.master == "yarn", "env SPARK_MASTER clobbered explicit yarn master"
    assert config.is_yarn is True


def test_explicit_executor_memory_survives_env():
    with patch.dict(os.environ, {"SPARK_EXECUTOR_MEMORY": "1g"}, clear=False):
        config = HDFSConfig(executor_memory="16g")
    assert config.executor_memory == "16g"


def test_explicit_master_survives_env():
    with patch.dict(os.environ, {"SPARK_MASTER": "yarn"}, clear=False):
        config = HDFSConfig(master="spark://myhost:7077")
    assert config.master == "spark://myhost:7077"


def test_explicit_yarn_queue_survives_env():
    with patch.dict(os.environ, {"YARN_QUEUE": "other"}, clear=False):
        config = HDFSConfig(yarn_queue="analytics")
    assert config.yarn_queue == "analytics"


def test_env_still_applies_when_unset():
    # When the caller does NOT set the field, the env fallback must still work.
    with patch.dict(os.environ, {"SPARK_MASTER": "spark://h:7077"}, clear=False):
        config = HDFSConfig()
    assert config.master == "spark://h:7077"
