Reporting
=========

Output generation: charts, PDFs, PowerPoint, hex cartograms, 3D maps, branded
multi-client reports.

.. automodule:: siege_utilities.reporting
   :members:
   :show-inheritance:

Charts and Visualization
------------------------

.. automodule:: siege_utilities.reporting.chart_generator
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.chart_types
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.wave_charts
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.legend_manager
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.image_utils
   :members:
   :show-inheritance:

Design-language charts
~~~~~~~~~~~~~~~~~~~~~~

These opt-in chart methods return ReportLab images. Install the ``reporting``
extra for Matplotlib and ReportLab. The five ``create_*`` methods below also
have top-level ``siege_utilities`` wrappers.

* ``create_sparkline`` draws a compact trend, marking the last observation.
  Missing values break the line rather than dipping to zero.
* ``create_dot_plot`` ranks categories by a single numeric value, omitting
  missing observations. Pass ``sort=False`` to retain input order.
* ``create_histogram`` bins raw observations, excluding missing values. The
  default p50 and p90 markers use linear interpolation; pass
  ``percentiles=()`` to hide them.
* ``create_status_panel`` renders a title and a message in place of a chart,
  for example when a metric was not collected.
* ``create_status_strip`` uses one lane per entity. Supply rows with ``name``
  and a string of one-character ``slots``. The default codes are ``U`` (up),
  ``D`` (down), ``M`` (maintenance), and ``?`` (unknown). Short lanes are
  padded with ``?``; custom legends must include it.

For composition, pass ``chart_type="stacked"`` to ``create_bar_chart`` with
``group_by`` naming the series column and ``y_column`` naming the measure, for
example ``chart_type="stacked", group_by="series_id", y_column="count"``.
If omitted, ``y_column`` defaults to the first numeric column, which could be
the series ID rather than the measure. Positive and negative segments stack
independently; the label shows the net total. Missing and non-finite values
are excluded before summing; an all-missing category has no total label,
unlike a category with a real zero. Existing bar modes are unchanged.

Chart Engines
-------------

.. automodule:: siege_utilities.reporting.engines
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.engines.base_engine
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.engines.bar_engine
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.engines.composite_engine
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.engines.map_engine
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.engines.stats_engine
   :members:
   :show-inheritance:

Reports and Documents
---------------------

Sorted tables
~~~~~~~~~~~~~

``ReportGenerator.add_table_section``, ``PowerPointGenerator.add_table_slide``
and ``ContentPageTemplate.add_table`` accept ``sort_by`` and ``sort_order``.
Supply row-list column labels separately with ``headers=[...]``; without
``headers`` every row is sorted as data. The report and PowerPoint builders
accept DataFrames and use their column names as headers;
``ContentPageTemplate.add_table`` accepts row lists, not DataFrames.
When migrating a row list that embeds its own header, move that first row to
``headers`` before sorting by column name.

Currency symbols (``$ € £ ¥ ₹ ₩``), comma thousands separators, percentages,
accounting negatives such as ``($1,200)`` and Unicode minus ``−`` sort by
numeric value. Decimal points use ``.``; locale-specific decimal commas are
not supported. Equal values retain input order. ``None``, NaN, pandas NA and
NaT remain last, in input order, for both ``asc`` and ``desc``. Standard
float spellings of text NaN (case-insensitive, with optional whitespace/sign)
are also missing. Embedded currency such as ``1$2`` remains ordinary text,
after numbers in ascending order and before them in descending order.


``SocialMediaReportGenerator`` and ``AnalyticsReportGenerator`` write PDFs
under their ``output_dir`` and return a ``pathlib.Path`` after rendering
succeeds. Each call uses a unique filename derived from the report title.
The PDFs include collected metrics, tables, insights and charts.
The social-media facade produces PDF only; PowerPoint generation is available
separately through ``PowerPointGenerator``.

``create_website_performance_report`` selects the requested metric names from
the input dictionary (or its ``metrics`` dictionary) and includes optional
``executive_summary``, ``charts``, ``tables`` and ``insights`` payload fields.
``create_custom_analytics_report`` accepts a DataFrame, a dictionary, a JSON
string, or a CSV path according to ``data_source``. Set ``report_config['title']``
to customize its PDF title.

.. automodule:: siege_utilities.reporting.report_generator
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.analytics_reports
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.social_media_reports
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.powerpoint_generator
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.idml_export
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.client_branding
   :members:
   :show-inheritance:

Analytics Reports
-----------------

.. automodule:: siege_utilities.reporting.analytics
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.analytics.analytics_reports
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.analytics.polling_analyzer
   :members:
   :show-inheritance:

Hex Cartograms
--------------

.. automodule:: siege_utilities.reporting.hex_cartogram
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.hex_cartogram.algorithms
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.hex_cartogram.components
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.hex_cartogram.coords
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.hex_cartogram.layouts
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.hex_cartogram.renderer
   :members:
   :show-inheritance:

3D Maps
-------

.. automodule:: siege_utilities.reporting.map_3d
   :members:
   :show-inheritance:

Pages
-----

.. automodule:: siege_utilities.reporting.pages
   :members:
   :show-inheritance:

.. automodule:: siege_utilities.reporting.pages.page_models
   :members:
   :show-inheritance:

