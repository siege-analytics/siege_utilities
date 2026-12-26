Analytics
=========

The analytics module provides utilities for working with analytics platforms —
the Facebook Business API and Google Analytics (UA and GA4) — plus the
pipeline / comparison / forecast statistics helpers. For Google Workspace
(Sheets, Docs, Slides, Drive) write APIs, see :doc:`google_workspace`.

Both platform connectors are **class-based**: construct a connector, then call
its retrieval and ``save_as_*`` methods. The pre-5.0 module-level helper
functions (``get_ad_accounts(access_token)`` etc.) were removed in favour of
these connectors.

Statistical analytics behavior in 5.0.0
---------------------------------------

The following contracts change the behavior shipped in 4.0.0:

* Pipeline inputs describe current stages, without transition history. Read
  ``report.stage_ratios`` and each ``StageRatio.ratio`` instead of
  ``report.conversions`` and ``ConversionRate.rate``. The ratio is the next
  stage's count divided by this stage's independent count. It can exceed 1.0;
  an empty denominator gives ``None``. It does not measure cohort conversion.
* ``PipelineAnalyzer(aging_threshold=30)`` alerts when an item has spent more
  than 30 days in its stage. The threshold is now a positive, finite day limit,
  with 30 as the default, replacing the multiplier of the stage average. Choose
  a day limit when migrating callers that supplied the old multiplier.
* Forecast inputs containing ``None``, NaN, or infinity yield an
  ``Insufficient data`` grade, ``insufficient-data`` bias direction, and
  ``None`` MAPE and bias for the overall series and affected groups. Valid
  subsets are not used to grade an incomplete group. ``n_observations`` counts
  all pairs; ``n_excluded`` counts pairs with zero actuals or missing/non-finite
  values. An all-zero overall series with no missing values still raises
  ``ValueError``; all-zero categories and periods are omitted from the
  category breakdown and trend fit.
* Trend analysis sorts labels lexicographically; use chronologically sortable
  labels such as ``2026-Q1`` or ISO dates. OLS fits the reported two-decimal
  period MAPEs exactly, with equally spaced periods. The fitted change over the
  whole span determines direction: below -1 percentage point is improving,
  above +1 is degrading, and the inclusive interval between them is stable, so
  a reported change of exactly 1.00 point is stable. Periods with all-zero
  actuals, insufficient data, or a MAPE or bias that overflows to a non-finite
  value are skipped; fewer than two valid periods gives ``None`` for direction.
* Health and risk tiers classify the reported two-decimal composite score.
  A raw score of 69.999 reported as 70.0 receives the tier for 70.0, including
  any corresponding risk intervention.
* Constructing ``ComparativeAnalyzer`` validates weights. Invalid weights
  raise ``ValueError``; accepted weights are normalized before ``compare``
  runs, keeping totals on the 1-5 scale regardless of input scale.
* Price sensitivity inputs must align respondents across all four sequences.
  Every respondent must satisfy
  ``too_cheap <= cheap <= expensive <= too_expensive``; ties are allowed.
  Inconsistent ordering raises ``ValueError`` with the zero-based response
  index before curve computation. No responses are reordered or dropped.

Module Overview
---------------

.. automodule:: siege_utilities.analytics
   :members:
   :undoc-members:
   :show-inheritance:

Facebook Business Analytics
---------------------------

.. automodule:: siege_utilities.analytics.facebook_business
   :members:
   :show-inheritance:

``FacebookBusinessConnector(access_token, app_id=None, app_secret=None)`` wraps
account, insight and page retrieval. ``batch_retrieve_facebook_data`` and the
``*_facebook_account_profile`` helpers compose it with the credential-profile
store.

.. code-block:: python

   from siege_utilities.analytics.facebook_business import FacebookBusinessConnector

   connector = FacebookBusinessConnector(access_token="…", app_id="…", app_secret="…")

   accounts = connector.get_ad_accounts()                 # -> list[dict]
   insights = connector.get_ad_insights(                  # -> pandas.DataFrame
       ad_account_id="act_123456789",
       start_date="2026-01-01",
       end_date="2026-01-31",
       fields=["impressions", "clicks", "spend", "ctr"],
   )
   connector.save_as_pandas(insights, "fb_insights.parquet")   # or format="csv"

Google Analytics
----------------

.. automodule:: siege_utilities.analytics.google_analytics
   :members:
   :show-inheritance:

``GoogleAnalyticsConnector`` supports OAuth2 and service-account auth (choose
with ``auth_method=``); the ``create_ga_connector_with_*`` factories build and
authenticate one for you. Retrieve with ``get_ga4_data`` (GA4) or
``get_ua_data`` (Universal Analytics).

.. code-block:: python

   from siege_utilities.analytics.google_analytics import (
       create_ga_connector_with_service_account,
   )

   connector = create_ga_connector_with_service_account(service_account_data=sa_dict)
   df = connector.get_ga4_data(                           # -> pandas.DataFrame
       property_id="123456789",
       start_date="2026-01-01",
       end_date="2026-01-31",
       metrics=["sessions", "activeUsers", "screenPageViews"],
       dimensions=["date"],
   )
   connector.save_as_pandas(df, "ga4_sessions.parquet")
