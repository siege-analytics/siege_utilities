Installation Troubleshooting
============================

Geospatial Extras and GDAL
--------------------------

As of the GDAL-optional-extra split, the ``[geo]`` extra installs the
geospatial stack (GeoPandas, Shapely, Fiona, PyProj, rtree, PySAL, etc.).
On supported Python/platform combinations, compatible binary wheels bundle
the needed GDAL/GEOS/PROJ libraries, so a normal pip install does not need
system GDAL::

    pip install siege-utilities[geo]

System GDAL is needed in these cases:

1. **You import ``osgeo`` directly** (``from osgeo import gdal, ogr,
   osr``). Install the dedicated ``[gdal]`` extra, pinned to your system
   libgdal — the OSGeo ``gdal`` wheel must match the installed libgdal
   version exactly, which a bare ``pip install siege-utilities[geo,gdal]``
   does *not* guarantee (it resolves the newest ``gdal`` in ``>=3.6,<4``).
   Install system GDAL first, then pin to it — this is the path CI
   exercises::

       # Ubuntu / Debian
       sudo apt-get install -y gdal-bin libgdal-dev libgeos-dev libproj-dev
       pip install siege-utilities[geo]
       pip install "gdal==$(gdal-config --version)"

2. **GeoDjango / PostGIS** (``[geodjango]``). Django's
   ``django.contrib.gis`` backend loads the system libgdal directly (via
   ctypes), so it needs ``gdal-bin libgdal-dev`` installed, but **not**
   the OSGeo ``gdal`` Python package::

       sudo apt-get install -y gdal-bin libgdal-dev libgeos-dev libproj-dev
       pip install siege-utilities[geodjango]

3. **Building Fiona, Rasterio or Pyogrio from source.** If pip cannot use a
   compatible wheel and builds one of these packages locally, install the GDAL development
   libraries first. This does not mean the ``[gdal]`` extra is installed;
   that extra provides the native ``osgeo`` Python bindings. See the
   `Fiona <https://fiona.readthedocs.io/en/stable/install.html>`_ and
   `Pyogrio <https://pyogrio.readthedocs.io/en/latest/install.html>`_ and
   `Rasterio <https://rasterio.readthedocs.io/en/stable/installation.html>`
   installation prerequisites.

   Avoid mixing a Fiona wheel with Pyogrio built against system GDAL: Fiona's
   bundled GDAL and the system GDAL used by Pyogrio can be incompatible, causing
   driver errors even for supported formats. Keep both packages on the same GDAL
   library. If Pyogrio uses system GDAL, Pyogrio recommends reinstalling Fiona
   from source against that same library. Set ``GDAL_CONFIG`` to the matching
   ``gdal-config`` when it is not already first on ``PATH``, and ensure the
   runtime linker can find that GDAL library. Disable pip's wheel cache so it
   cannot reuse an incompatible Fiona wheel, then restart the interpreter::

       pip uninstall fiona
       pip install fiona --no-binary fiona --no-cache-dir

   See the `Pyogrio installation troubleshooting guide
   <https://pyogrio.readthedocs.io/en/latest/install.html#troubleshooting-installation-errors>`_.

System Dependencies (only for the cases above)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Ubuntu / Debian::

    sudo apt-get update
    sudo apt-get install -y \
        gdal-bin libgdal-dev \
        libgeos-dev libgeos++-dev \
        libproj-dev proj-bin \
        libspatialindex-dev \
        libsqlite3-mod-spatialite
    pip install "gdal==$(gdal-config --version)"   # only if you need osgeo

macOS (Homebrew)::

    brew install gdal geos proj spatialindex
    pip install "gdal==$(gdal-config --version)"   # only if you need osgeo

Windows (conda)::

    conda install -c conda-forge gdal geopandas
    pip install siege-utilities[geo]

Choosing the Right Extras
-------------------------

.. list-table::
   :header-rows: 1

   * - Extra
     - System GDAL?
     - What You Get
   * - ``[geo]``
     - No with compatible wheels; source builds of Fiona or Rasterio need it
     - GeoPandas, Shapely, Fiona, PyProj, spatial joins, choropleths,
       isochrones and interpolation
   * - ``[gdal]``
     - Yes (version-matched)
     - The native OSGeo ``gdal`` Python bindings (``from osgeo import
       gdal``). Add on top of ``[geo]`` only when you import ``osgeo``
       directly; pin to ``gdal==$(gdal-config --version)``
   * - ``[geodjango]``
     - Yes (libgdal at runtime)
     - Django ORM + DRF-GIS + PostGIS spatial queries

Common Errors
--------------

**"Could not find GDAL library" (django.core.exceptions.ImproperlyConfigured)**
    For GeoDjango/PostGIS, install system GDAL (``gdal-bin libgdal-dev``).
    The ``[geo]`` extra avoids system GDAL when compatible binary wheels are
    available; building Fiona or Rasterio from source needs libgdal. Pyogrio
    may not be installed with older supported GeoPandas versions; when installed
    from source it also needs libgdal.

**"OSError: cannot load library 'libgeos_c.so'"**
    GEOS not installed (GeoDjango path). On Ubuntu: ``sudo apt install libgeos-dev``.

**"ModuleNotFoundError: No module named 'osgeo'"**
    You imported the native OSGeo bindings without the ``[gdal]`` extra.
    Install system GDAL, then ``pip install "gdal==$(gdal-config --version)"``.

**"Python bindings of GDAL X require at least libgdal X, but Y was found"**
    The OSGeo ``gdal`` wheel does not match your system libgdal. Pin it:
    ``pip install "gdal==$(gdal-config --version)"``. Do not rely on a bare
    ``[geo,gdal]``, which installs the newest compatible ``gdal``.

**DuckDB spatial "Extension ... not found"**
    DuckDB spatial extension needs internet access on first load. Run::

        import duckdb
        conn = duckdb.connect()
        conn.execute("INSTALL spatial; LOAD spatial")

**PostGIS "relation does not exist"**
    Run migrations first: ``python manage.py migrate``.
    Ensure PostGIS extension is enabled: ``CREATE EXTENSION IF NOT EXISTS postgis;``

**macOS: "ArrowKeyError: ... filesystem with scheme 'file': already registered"**
    On macOS with Homebrew GDAL, importing ``django.contrib.gis.gdal`` (which
    loads the system libgdal) and then calling a pyarrow writer such as
    ``DataFrame.to_parquet`` after ``django.setup()`` can raise this. Homebrew's
    GDAL and pyarrow both register a ``file`` filesystem handler in the same
    process, and the second registration fails. This is a local-dev
    binary-linkage pathology only: it does not affect Linux CI (the 3.11-3.14
    matrix runs the census parquet-cache tests green on manylinux wheels) or
    production. No library change is warranted (#1367). For a local run that
    hits it, disable the plugin that triggers the early GDAL import
    (``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1``) or use a non-GDAL local environment
    (skip the ``[geodjango]``/``[gdal]`` extras) for parquet work.

pandas is capped below 3.0
--------------------------

All extras pin ``pandas>=2.0.0,<3.0``. pandas 3.0 (released 2026-01-21) makes
the dedicated string dtype the default; when pyarrow is installed that dtype
is Arrow-backed, so ``.str`` operations dispatch into ``pyarrow.compute`` and
segfault on the current native stack (#1365). The cap is deliberate, not
stale — lifting it is a verification task, not a version bump:

#. In a throwaway branch, drop the ``<3.0`` bound on every extra and relock
   (``uv lock``).
#. Run the **full** ``test (3.x)`` matrix (not just the local suite) plus the
   ``pandas floor`` leg; watch specifically for a ``pyarrow.compute`` segfault
   in ``.str`` operations on the native (GDAL-capable) legs, which a
   pandas-only local run will not surface.
#. Only widen the bound once that is green across the matrix, and record the
   validated pandas/pyarrow versions in the ``pyproject.toml`` comment.

Until that verification lands, keep the cap. See #1367 for the tracking
decision.
