Integrations
============

Third-party integration substrates. Each integration is lazy-imported and
installed via its own extra, so it adds no import cost until used.

TMC Parsons
-----------

New in 9.0.0 (#1148). The Parsons substrate bridges the
`Parsons <https://www.parsonsproject.org/>`_ progressive-data toolkit into the
siege stack. Install it via the ``parsons-*`` extras; import from
``siege_utilities.integrations.parsons``.

It provides:

- **Table ↔ DataFrame adapter** — ``dataframe_to_parsons_table`` and
  ``parsons_table_to_dataframe`` convert between a pandas ``DataFrame`` and a
  Parsons ``Table``.
- **Credential-profile → constructor-kwarg bridge** — ``bridge_credentials``
  maps a siege credential profile onto a Parsons connector's constructor
  keyword arguments, driven by ``ConnectorSpec`` / ``ConnectorKwargSpec`` and
  the ``CONNECTOR_KWARG_MAPS`` table.
- **Exception mapping** — ``map_parsons_exception`` and the ``translate_errors``
  decorator map Parsons and transport exceptions onto the siege
  ``ConnectorError`` hierarchy, so callers handle one error family.
- **Connector wrappers** — ``SiegeVAN`` and ``SiegeEveryAction`` wrap the VAN /
  EveryAction connectors; ``VAN_SUPPORTED_OBJECT_TYPES`` lists the object types
  the VAN wrapper understands.

.. note::

   The full API reference for this substrate is not auto-generated here yet:
   its autodoc cross-references and one docstring surface pre-existing Sphinx
   warnings that are tracked in the docs-hygiene follow-up (#2548). Until that
   lands, treat this page and ``CHANGELOG.md`` as the reference for the Parsons
   integration surface.
