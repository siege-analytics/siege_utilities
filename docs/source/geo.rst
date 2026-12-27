Geographic Utilities
====================

The geographic utilities package provides comprehensive tools for working with geographic data, including enhanced Census utilities, intelligent data selection, and spatial analysis capabilities.

.. toctree::
   :maxdepth: 2
   :caption: Contents:

   geocoding
   api/siege_utilities/geo/spatial_data
   api/siege_utilities/geo/census_dataset_mapper
   api/siege_utilities/geo/census_data_selector

Installation
------------

The geo package installs as a pure-Python stack — its wheels bundle their own
GDAL/GEOS/PROJ, so it needs no system GDAL. The native OSGeo bindings are a
separate opt-in extra:

.. code-block:: bash

   # Geospatial (geopandas, fiona, shapely, pyproj, rtree, tobler, osmnx, pysal)
   pip install siege-utilities[geo]         # NO system GDAL required

   # GeoDjango spatial platform (system libgdal at runtime + PostgreSQL)
   pip install siege-utilities[geodjango]   # geo use + Django, DRF-GIS, psycopg2

   # Native OSGeo bindings (only if you import `osgeo` directly) — pin to your
   # system libgdal; the path CI exercises. A bare [geo,gdal] resolves the
   # newest gdal in >=3.6,<4 and fails to build against an older libgdal.
   pip install siege-utilities[geo]
   pip install "gdal==$(gdal-config --version)"

**Runtime capability detection** reports what is actually importable as a tier
(``"geodjango"``, ``"geo"``, ``"geo-lite"``, or ``"none"``) — distinct from the
pip extras above. The ``"geo-lite"`` tier means the lightweight subset
(shapely/pyproj) is present but GeoPandas is not; it is a detected capability
level, not a pip extra.

.. code-block:: python

   from siege_utilities.geo.capabilities import geo_capabilities

   caps = geo_capabilities()
   # {'shapely': True, 'pyproj': True, 'geopandas': False, 'fiona': False, ...}

Functions that require full ``[geo]`` dependencies raise ``ImportError`` with
installation instructions when GeoPandas is unavailable (the ``"geo-lite"``
capability tier). See ``docs/MANAGED_ENVIRONMENTS.md`` for setup guides for
Azure Databricks, Google Colab, and AWS SageMaker.

Isochrones and CRS
------------------

The isochrone module supports ORS and Valhalla providers with configurable CRS,
retry logic, and domain-specific exceptions (``IsochroneError``,
``IsochroneNetworkError``, ``IsochroneProviderError``).

.. code-block:: python

   from siege_utilities.geo.isochrones import get_isochrone
   from siege_utilities.geo.crs import set_default_crs

   # Set project-wide default CRS
   set_default_crs("EPSG:2263")  # NY State Plane

   # Get a 15-minute walk isochrone (returned in your default CRS)
   isochrone = get_isochrone(latitude=40.7128, longitude=-74.0060, travel_time_minutes=15)

See ``docs/ISOCHRONES_AND_WKLS.md`` for full details on provider configuration,
timeout handling, and the ``crs`` parameter available on all spatial-returning functions.

Overview
--------

The geographic utilities package offers a complete solution for geographic data analysis:

* **Enhanced Census Utilities**: Dynamic discovery and download of Census TIGER/Line boundaries
* **Intelligent Data Selection**: Automatic recommendation of the best Census datasets for your analysis needs
* **Spatial Data Processing**: Comprehensive tools for working with geographic boundaries and spatial data
* **Geocoding Services**: Address geocoding and reverse geocoding capabilities
* **Data Integration**: Seamless integration with external data sources and analytics platforms

Key Features
------------

Census Data Intelligence
~~~~~~~~~~~~~~~~~~~~~~~~

The new Census Data Intelligence system makes Census data human-comprehensible by:

* **Automatic Dataset Selection**: Intelligently recommends the best Census datasets based on your analysis type, geography level, and time requirements
* **Relationship Mapping**: Maps relationships between different Census surveys (Decennial, ACS 1-year/5-year, Economic Census, Population Estimates)
* **Quality Guidance**: Provides methodology notes, quality checks, and reporting considerations
* **Pitfall Prevention**: Helps avoid common mistakes like using incompatible datasets or ignoring margins of error

**Example Usage**:

.. code-block:: python

   from siege_utilities.geo import select_census_datasets
   
   # Get recommendations for demographic analysis at tract level
   recommendations = select_census_datasets(
       analysis_type="demographics",
       geography_level="tract",
       variables=["population", "income", "education"]
   )
   
   # System automatically recommends ACS 5-Year Estimates (2020)
   # because it provides stable, detailed data at tract level
   primary_dataset = recommendations["primary_recommendation"]["dataset"]
   print(f"Use {primary_dataset} for your analysis")

Enhanced Census Utilities
~~~~~~~~~~~~~~~~~~~~~~~~~

* **Dynamic Discovery**: Automatically discovers available Census years and boundary types
* **SSL Fallback**: Robust handling of network issues with automatic fallback mechanisms
* **Comprehensive State Information**: Complete FIPS codes, names, and abbreviations for all states
* **Multiple Geography Levels**: Support for counties, tracts, block groups, and more
* **Parameter Validation**: Robust validation of input parameters with helpful error messages

Spatial Data Processing
~~~~~~~~~~~~~~~~~~~~~~~

* **Format Conversion**: Convert between GeoJSON, Shapefile, and other spatial formats
* **Coordinate System Transformation**: Transform data between different coordinate reference systems
* **Database Integration**: Connect to PostGIS and other spatial databases
* **Optional DuckDB Support**: Lightweight spatial operations with optional DuckDB integration

Geocoding Services
~~~~~~~~~~~~~~~~~~

* **Address Geocoding**: Convert addresses to geographic coordinates
* **Reverse Geocoding**: Convert coordinates to addresses
* **Batch Processing**: Process multiple addresses efficiently
* **Multiple Providers**: Support for various geocoding services

Installation
------------

.. code-block:: bash

   # Geospatial — pure-Python (bundled-GDAL wheels), no system GDAL required
   pip install siege-utilities[geo]

   # Geospatial + Django/PostGIS (system libgdal at runtime)
   pip install siege-utilities[geodjango]

   # Development
   pip install siege-utilities[geo,dev]

Quick Start
-----------

1. **Get Census Data Intelligence**:

   .. code-block:: python

      from siege_utilities.geo import get_census_intelligence
      
      mapper, selector = get_census_intelligence()
      
      # Get dataset recommendations
      recommendations = selector.select_datasets_for_analysis(
          "demographics", "tract"
      )

2. **Download Census Boundaries**:

   .. code-block:: python

      from siege_utilities.geo.spatial_data import CensusDataSource

      # Download county boundaries for California
      counties = CensusDataSource().get_geographic_boundaries(
          year=2020,
          geographic_level="county",
          state_fips="06"
      )

3. **Use Intelligent Data Selection**:

   .. code-block:: python

      from siege_utilities.geo import quick_census_selection
      
      # Quick selection for business analysis
      result = quick_census_selection("business", "county")
      print(f"Use {result['recommendations']['primary_recommendation']['dataset']}")

Analysis Types Supported
------------------------

The intelligent data selection system recognizes these analysis types:

* **demographics** - Population, age, race, ethnicity, income, education
* **housing** - Housing units, value, rent, tenure, vacancy
* **business** - Business counts, employment, industry, payroll
* **transportation** - Commute time, transportation mode, vehicle availability
* **education** - Education level, school enrollment, field of study
* **health** - Health insurance, disability status, veteran status
* **poverty** - Poverty status, public assistance, income

Geography Levels Supported
--------------------------

* **nation** - Country-level data
* **state** - State-level data
* **county** - County-level data
* **tract** - Census tract (neighborhood-level)
* **block_group** - Block group (sub-neighborhood)
* **block** - Census block (smallest unit)
* **place** - City/town data
* **zip_code** - ZIP code areas
* **cbsa** - Metropolitan areas

Census Survey Types
-------------------

* **Decennial Census** - Complete count every 10 years (highest reliability)
* **ACS 5-Year Estimates** - 5-year rolling average (stable, detailed data)
* **ACS 1-Year Estimates** - Single year estimates (recent, large areas only)
* **Economic Census** - Business establishment counts every 5 years
* **Population Estimates** - Annual estimates between decennial censuses

Data Quality and Reliability
----------------------------

* **HIGH** - Decennial Census, Economic Census (100% counts)
* **MEDIUM** - ACS 5-year estimates (sample-based with margins of error)
* **LOW** - ACS 1-year estimates (higher margins of error)
* **ESTIMATED** - Population estimates (modeled from administrative records)

Best Practices
--------------

* Always check margins of error for ACS estimates
* Use consistent survey types for comparisons
* Consider geography limitations when selecting data
* Validate data against known benchmarks
* Document your data sources and methodology
* Use the intelligent selector to avoid common pitfalls

Examples
--------

Use the maintained example module:

* ``siege_utilities/examples/enhanced_features_demo.py`` - examples of enhanced Census and package features

For detailed API documentation, see :doc:`api/siege_utilities/geo/spatial_data`.
