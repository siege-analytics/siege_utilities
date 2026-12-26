Runtime
=======

Runtime-environment guards: detect the execution environment and fail fast when
the library is run somewhere it does not support. ``is_databricks_runtime``
reports whether the process is on Databricks; ``diagnose_environment`` collects
a diagnostic snapshot; ``ensure_compatible`` raises ``RuntimeGuardError`` when a
required runtime condition is not met; ``purge_stale_modules`` clears stale
cached imports (useful in long-lived notebook kernels).

.. automodule:: siege_utilities.runtime
   :members:
   :show-inheritance:
