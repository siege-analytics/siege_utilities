HDFS Operations
===============

The ``siege_utilities.distributed.hdfs_operations`` module builds a configured
Spark session and stages data into HDFS for distributed processing. It is
driven by an :class:`~siege_utilities.distributed.hdfs_config.HDFSConfig` and
exposes an :class:`~siege_utilities.distributed.hdfs_operations.AbstractHDFSOperations`
instance via the :func:`~siege_utilities.distributed.hdfs_operations.create_hdfs_operations`
factory, with :func:`~siege_utilities.distributed.hdfs_operations.setup_distributed_environment`
as a one-shot convenience.

The pre-refactor module-level file helpers (``list_hdfs_files``,
``copy_to_hdfs``, ``copy_from_hdfs``) were removed; stage data with
``AbstractHDFSOperations.sync_directory_to_hdfs`` and compose over it with Spark.

Module Overview
---------------

.. automodule:: siege_utilities.distributed.hdfs_operations
   :members:
   :show-inheritance:

Usage
-----

Construct a config, create the operations object, then build a Spark session or
sync a directory into HDFS. ``setup_distributed_environment`` does the
construct-stage-build sequence in one call.

.. code-block:: python

   from siege_utilities.distributed.hdfs_config import HDFSConfig
   from siege_utilities.distributed.hdfs_operations import create_hdfs_operations

   config = HDFSConfig(master="local[*]", hdfs_base_directory="/data/")
   hdfs_ops = create_hdfs_operations(config)

   status = hdfs_ops.check_hdfs_status()          # probe the configured HDFS
   spark = hdfs_ops.create_spark_session()        # configured SparkSession
   hdfs_ops.sync_directory_to_hdfs("/local/data") # stage local data into HDFS

.. code-block:: python

   from siege_utilities.distributed.hdfs_operations import setup_distributed_environment

   # one-shot: build HDFS ops + stage data + return a ready Spark session
   result = setup_distributed_environment(config, data_path="/local/data")
