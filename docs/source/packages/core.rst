Core
====

Shared base classes and core abstractions: logging, string utilities, SQL
safety.

.. automodule:: siege_utilities.core
   :members:
   :show-inheritance:

Submodules
----------

.. automodule:: siege_utilities.core.logging
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.core.string_utils
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.core.sql_safety
   :members:
   :show-inheritance:

Package introspection
---------------------

Top-level helpers for discovering what the installed package provides and
whether its optional dependencies are available.

.. autofunction:: siege_utilities.check_dependencies

.. autofunction:: siege_utilities.get_available_functions

.. autofunction:: siege_utilities.get_function_help

.. autofunction:: siege_utilities.get_package_info
