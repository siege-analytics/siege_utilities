About Siege Utilities
=====================

Siege Utilities is the shared Python toolkit behind Siege Analytics data
engineering, data science, and geospatial workflows. It helps compose domain
data with location and time, scale analysis across compute engines, and
communicate results through reports and maps.

What it provides
----------------

- **Geospatial foundations:** geocoding, Census data and boundaries, GEOID
  handling, coordinate reference systems, spatial operations, and pluggable
  providers.
- **Data and compute tools:** one DataFrame API over pandas, DuckDB, Spark and
  PostGIS, Databricks, Trino and Unity Catalog integrations, plus domain
  packages for political, economic, education, survey, and analytics
  workflows.
- **Outputs and integrations:** branded PDF reports, PowerPoint and chart
  generation, Google Workspace APIs, analytics and CRM connectors (Salesforce,
  HubSpot, Zoho, Microsoft Dynamics 365), configuration, and reusable file
  operations.

The package is modular: install only the extras your workflow needs. With
compatible binary wheels, ``[geo]`` can be installed without system GDAL;
building Fiona or Rasterio from source requires libgdal. Pyogrio is available
depending on the resolved GeoPandas version; if installed from source, it also
requires libgdal. Native ``osgeo`` bindings and
GeoDjango/PostGIS have separate installation paths. See :doc:`getting_started`
and the :doc:`installation_troubleshooting` guide.

Releases and license
--------------------

Each release is published to `PyPI <https://pypi.org/project/siege-utilities/>`_
from a verified version tag on ``main``. See the
`release notes <https://github.com/siege-analytics/siege_utilities/releases>`_
and the `changelog <https://github.com/siege-analytics/siege_utilities/blob/main/CHANGELOG.md>`_,
whose **BREAKING** sections describe breaking changes, most with a migration
note; read them before upgrading across a major version.

Siege Utilities is licensed under Apache-2.0 from 6.0.0 on. Earlier releases
keep the terms they were published under; see :doc:`license_model`.

Project links
-------------

- `Source code and issue tracker <https://github.com/siege-analytics/siege_utilities>`_
- `PyPI package <https://pypi.org/project/siege-utilities/>`_
- `Siege Analytics <https://siegeanalytics.com/>`_
