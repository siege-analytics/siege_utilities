development — Internal Development Tooling
==========================================

Utilities for package development, testing infrastructure, and
code quality automation.

.. automodule:: siege_utilities.development
   :members:
   :undoc-members:
   :show-inheritance:

Architecture analysis
---------------------

Introspection and diagram helpers: analyze a function, class, module or package
structure (``analyze_*``) and render the result as a Mermaid/RST/text diagram
(``generate_*_diagram``), or emit dependency manifests.
(``analyze_package_structure`` and ``generate_architecture_diagram`` are already
documented under ``siege_utilities.development`` above and are excluded here to
avoid a duplicate description.)

.. automodule:: siege_utilities.development.architecture
   :members:
   :show-inheritance:
   :exclude-members: analyze_package_structure, generate_architecture_diagram
