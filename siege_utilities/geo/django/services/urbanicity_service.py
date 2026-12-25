"""
Urbanicity classification service for Census tracts.

NCES EDGE locale codes (11-43) are determined by *membership* — whether a
location sits inside an Urbanized Area, a principal city of that UA, or an
Urban Cluster — and the City/Suburb size is set by the *principal-city* or
*Urbanized-Area* population. The pre-#2177 implementation substituted **tract**
population for those populations and used distance-to-UA to decide City vs
Suburb, which is not the NCES rule: it made every dense urban tract come out
``town_*`` / ``rural_*`` (a Manhattan tract classified as ``town_fringe``).
See issues #1443 and #2186.

This service now implements the NCES-correct rule by delegating the decision
tree to :func:`siege_utilities.config.nces_constants.classify_urbanicity`
(the same pure-Python core the spatial
:class:`siege_utilities.geo.locale.NCESLocaleClassifier` uses), feeding it
membership and population inputs computed from the Django models:

* **Urbanized-Area / Urban-Cluster membership and distance** — PostGIS spatial
  queries against :class:`~siege_utilities.geo.django.models.census_extended.UrbanArea`
  (``ua_type`` ``"UA"``/``"UC"``).
* **Principal-city membership** — point-in-polygon against
  :class:`~siege_utilities.geo.django.models.boundaries.Place` rows whose GEOID
  is in the OMB principal-cities list (fetched by
  :class:`siege_utilities.geo.providers.omb_delineation.OMBDelineationProvider`,
  or injected for tests).
* **Populations** — Urbanized-Area population from ``UrbanArea.population``
  (#2186) and principal-city population from
  :class:`~siege_utilities.geo.django.models.demographics.DemographicSnapshot`
  rows for the ``Place`` content type.

"Correct data or raise", never "approximate": a tract whose resolved
City/Suburb subtype needs a population the data does not carry is **left
unclassified and counted** (``skipped_no_ua_population`` /
``skipped_no_city_population``) rather than guessed. Whole-run precondition
failures (no Urban-Area boundaries for the vintage, no principal-city source)
raise instead of silently returning an empty success.

Usage::

    from siege_utilities.geo.django.services import UrbanicityClassificationService

    service = UrbanicityClassificationService()
    result = service.classify(year=2020, state_fips="06")
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Iterable, Optional

log = logging.getLogger(__name__)

__all__ = [
    'ClassificationResult',
    'UrbanicityClassificationService',
]


# Meters per mile — used to convert GeoDjango distance (meters) to miles
# for the NCES threshold comparisons.
_METERS_PER_MILE = 1_609.344


@dataclass
class ClassificationResult:
    """Result of an urbanicity classification run."""

    classified: int = 0
    skipped_no_population: int = 0
    skipped_no_urban_area: int = 0
    skipped_no_point: int = 0
    # #2186: a tract resolved to a City/Suburb whose sizing population the
    # data does not carry is left unclassified and counted here — never sized
    # from a substitute (e.g. tract) population.
    skipped_no_ua_population: int = 0
    skipped_no_city_population: int = 0
    errors: list = field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return (
            self.classified
            + self.skipped_no_population
            + self.skipped_no_urban_area
            + self.skipped_no_point
            + self.skipped_no_ua_population
            + self.skipped_no_city_population
        )


class UrbanicityClassificationService:
    """
    Classify Census tracts into NCES locale codes (membership-driven).

    The classification is set by Urbanized-Area / principal-city / Urban-Cluster
    *membership*, with City/Suburb size from the principal-city or
    Urbanized-Area population — not from the tract's own population or its
    distance to a UA (issues #1443, #2186).
    """

    def __init__(
        self,
        principal_city_geoids: Optional[Iterable[str]] = None,
        principal_city_vintage: Optional[int] = None,
        omb_cache_dir: Optional[str] = None,
    ):
        """
        Args:
            principal_city_geoids: Explicit set of 7-digit principal-city place
                GEOIDs. When ``None``, the OMB delineation list is fetched via
                :class:`OMBDelineationProvider` at classify time. Injecting a
                set keeps tests offline and deterministic.
            principal_city_vintage: OMB delineation vintage to fetch when
                ``principal_city_geoids`` is None. Defaults to the provider's
                default vintage.
            omb_cache_dir: Cache directory handed to the OMB provider.
        """
        self._principal_city_geoids = (
            frozenset(principal_city_geoids)
            if principal_city_geoids is not None
            else None
        )
        self._principal_city_vintage = principal_city_vintage
        self._omb_cache_dir = omb_cache_dir

    def _resolve_principal_city_geoids(self) -> frozenset:
        """Return the principal-city GEOID set, fetching it if not injected.

        Raises:
            ValueError: If the OMB principal-city source cannot be obtained —
                without it City and Suburb cannot be distinguished, so the run
                must fail loudly rather than misclassify every City as Suburb.
        """
        if self._principal_city_geoids is not None:
            return self._principal_city_geoids

        from siege_utilities.geo.providers.omb_delineation import (
            OMBDelineationError,
            OMBDelineationProvider,
        )

        provider = OMBDelineationProvider(cache_dir=self._omb_cache_dir)
        vintage = self._principal_city_vintage or OMBDelineationProvider.DEFAULT_VINTAGE
        try:
            geoids = provider.principal_city_geoids(vintage)
        except OMBDelineationError as exc:
            raise ValueError(
                "Cannot classify urbanicity without the OMB principal-cities "
                "list: it is what separates City (in a principal city of a UA) "
                "from Suburb (in a UA but not a principal city). Supply "
                "principal_city_geoids explicitly or make vintage "
                f"{vintage} fetchable. ({exc})"
            ) from exc
        if not geoids:
            raise ValueError(
                f"OMB principal-cities list for vintage {vintage} is empty; "
                "refusing to classify (every City would collapse to Suburb)."
            )
        self._principal_city_geoids = geoids
        return geoids

    def classify(
        self,
        year: int,
        state_fips: Optional[str] = None,
        urban_area_year: Optional[int] = None,
        dataset: str = "acs5",
        batch_size: int = 500,
        overwrite: bool = False,
        srid: int = 4326,
    ) -> ClassificationResult:
        """
        Classify tracts for the given vintage year.

        Args:
            year: Census vintage year for tracts and demographics.
            state_fips: Limit to a single state (2-digit FIPS). If None,
                classifies all states.
            urban_area_year: Vintage year for UrbanArea boundaries.
                Defaults to *year*.
            dataset: Census dataset backing the principal-city
                DemographicSnapshot population (default ``"acs5"``).
            batch_size: Number of tracts to update per bulk_update call.
            overwrite: If False (default), skip tracts that already have a
                non-null urbanicity_code.
            srid: SRID for spatial operations (default 4326).

        Returns:
            ClassificationResult with per-outcome counts.

        Raises:
            ValueError: If a whole-run precondition is unmet — no UrbanArea
                boundaries for the vintage, or no obtainable principal-city
                source. These are not per-tract data gaps; classifying without
                them would misclassify systematically, so the run fails loudly.
        """
        from django.contrib.contenttypes.models import ContentType
        from django.contrib.gis.db.models.functions import Distance

        from siege_utilities.config.nces_constants import (
            LOCALE_CODE_TO_NUMERIC,
            classify_urbanicity,
        )
        from siege_utilities.geo.django.models import Place, Tract, UrbanArea
        from siege_utilities.geo.django.models.demographics import DemographicSnapshot

        urban_area_year = urban_area_year or year
        result = ClassificationResult()

        # --- Precondition: Urban-Area boundaries exist for the vintage -------
        ua_qs = UrbanArea.objects.filter(
            vintage_year=urban_area_year, geometry__isnull=False,
        )
        ua_only = ua_qs.filter(ua_type="UA")
        uc_only = ua_qs.filter(ua_type="UC")
        if not ua_qs.exists():
            raise ValueError(
                f"No UrbanArea boundaries with geometry for "
                f"vintage_year={urban_area_year}; load TIGER urban areas "
                f"(uac/uac20) before classifying urbanicity."
            )

        # --- Precondition: principal-city membership source -----------------
        principal_city_geoids = self._resolve_principal_city_geoids()

        # --- Principal-city population map (Place content type) -------------
        place_ct = ContentType.objects.get_for_model(Place)
        city_population = {}
        for geoid, pop in DemographicSnapshot.objects.filter(
            content_type=place_ct, dataset=dataset, year=year,
        ).values_list("object_id", "total_population"):
            if pop is not None:
                city_population[geoid] = pop

        # --- Urban-Area population map (UrbanArea.population, #2186) ---------
        ua_population = {
            geoid: pop
            for geoid, pop in ua_only.values_list("geoid", "population")
            if pop is not None
        }

        # --- Tract queryset -------------------------------------------------
        tracts_qs = Tract.objects.filter(vintage_year=year)
        if state_fips:
            tracts_qs = tracts_qs.filter(state_fips=state_fips)
        if not overwrite:
            tracts_qs = tracts_qs.filter(urbanicity_code__isnull=True)

        log.info(
            "Classifying %d tracts (year=%d, state=%s, overwrite=%s): "
            "%d UAs, %d UCs, %d principal cities, %d UA pops, %d city pops.",
            tracts_qs.count(), year, state_fips or "ALL", overwrite,
            ua_only.count(), uc_only.count(), len(principal_city_geoids),
            len(ua_population), len(city_population),
        )

        to_update = []

        def _flush():
            if to_update:
                Tract.objects.bulk_update(to_update, ["urbanicity_code"])
                to_update.clear()

        for tract in tracts_qs.iterator():
            point = tract.internal_point
            if point is None:
                result.skipped_no_point += 1
                continue

            # Step 1: Urbanized-Area membership.
            containing_ua = ua_only.filter(geometry__contains=point).first()

            if containing_ua is not None:
                # Step 2: principal-city membership decides City vs Suburb.
                containing_city = (
                    Place.objects.filter(
                        vintage_year=year,
                        geoid__in=principal_city_geoids,
                        geometry__contains=point,
                    ).first()
                )
                if containing_city is not None:
                    pc_pop = city_population.get(containing_city.geoid)
                    if pc_pop is None:
                        # In a principal city but its population is unknown:
                        # cannot size the City subtype. Leave unclassified.
                        result.skipped_no_city_population += 1
                        continue
                    subcategory = classify_urbanicity(
                        in_urbanized_area=True,
                        in_principal_city=True,
                        principal_city_population=pc_pop,
                    )
                else:
                    ua_pop = ua_population.get(containing_ua.geoid)
                    if ua_pop is None:
                        result.skipped_no_ua_population += 1
                        continue
                    subcategory = classify_urbanicity(
                        in_urbanized_area=True,
                        in_principal_city=False,
                        urbanized_area_population=ua_pop,
                    )
            else:
                # Not in a UA. Distance to nearest UA (miles) for Town/Rural.
                nearest_ua = (
                    ua_only.annotate(dist=Distance("geometry", point))
                    .order_by("dist")
                    .first()
                )
                if nearest_ua is None:
                    result.skipped_no_urban_area += 1
                    continue
                d_ua = nearest_ua.dist.m / _METERS_PER_MILE

                in_uc = uc_only.filter(geometry__contains=point).exists()
                d_uc = None
                if uc_only.exists():
                    nearest_uc = (
                        uc_only.annotate(dist=Distance("geometry", point))
                        .order_by("dist")
                        .first()
                    )
                    if nearest_uc is not None:
                        d_uc = nearest_uc.dist.m / _METERS_PER_MILE

                subcategory = classify_urbanicity(
                    in_urbanized_area=False,
                    in_urban_cluster=in_uc,
                    distance_to_ua_miles=d_ua,
                    distance_to_uc_miles=d_uc,
                )

            numeric_code = LOCALE_CODE_TO_NUMERIC.get(subcategory)
            if numeric_code is None:
                result.errors.append(
                    f"Tract {tract.geoid}: unknown subcategory '{subcategory}'"
                )
                continue

            tract.urbanicity_code = numeric_code
            to_update.append(tract)
            result.classified += 1

            if len(to_update) >= batch_size:
                _flush()

        _flush()

        log.info(
            "Classification complete: %d classified, %d no-point, "
            "%d no-UA, %d no-UA-pop, %d no-city-pop, %d errors.",
            result.classified, result.skipped_no_point,
            result.skipped_no_urban_area, result.skipped_no_ua_population,
            result.skipped_no_city_population, len(result.errors),
        )
        return result
