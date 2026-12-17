"""
Urbanicity classification service for Census tracts.

NCES EDGE locale codes (11-43) are determined by *membership* — whether a
location sits inside an Urbanized Area, a principal city of that UA, or an
Urban Cluster — and the City/Suburb size is set by the *principal-city* or
*Urbanized-Area* population. The earlier implementation here substituted
**tract** population for those populations and used distance-to-UA to decide
City vs Suburb, which is not the NCES rule: it made every dense urban tract
come out ``town_*`` / ``rural_*`` (a Manhattan tract classified as
``town_fringe``). See issue #1443.

Correct classification therefore needs PL 94-171 / DHC population counts keyed
by Urbanized-Area ID and 7-digit place GEOID, plus PCICBSA / OMB principal-city
designations — the same sources that
``siege_utilities.geo.locale.NCESLocaleClassifier.from_census_year`` requires
and that are not yet sourced. Rather than persist wrong locale codes, this
service now fails loudly (``classify`` raises). Use the published-boundary
path (``NCESLocaleClassifier.from_nces_boundaries``) for years NCES publishes,
or construct ``NCESLocaleClassifier`` directly with externally sourced
populations and principal-city boundaries.

Usage::

    from siege_utilities.geo.django.services import UrbanicityClassificationService

    service = UrbanicityClassificationService()
    result = service.classify(year=2020, state_fips="06")  # raises NotImplementedError
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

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
    errors: list = field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return (
            self.classified
            + self.skipped_no_population
            + self.skipped_no_urban_area
            + self.skipped_no_point
        )


class UrbanicityClassificationService:
    """
    Classify Census tracts into NCES locale codes.

    Correct NCES classification is membership-driven (Urbanized Area /
    principal city / Urban Cluster) with City/Suburb size set by the
    principal-city or Urbanized-Area population. Those population and
    principal-city sources are not yet integrated here (see module docstring
    and issue #1443), so ``classify`` fails loudly instead of persisting
    approximate, wrong codes derived from tract population and distance.
    """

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
            state_fips: Limit to a single state (2-digit FIPS).  If None,
                classifies all states.
            urban_area_year: Vintage year for UrbanArea boundaries.
                Defaults to *year*.
            dataset: Census dataset used for the DemographicSnapshot
                (default ``"acs5"``).
            batch_size: Number of tracts to update per bulk_update call.
            overwrite: If False (default), skip tracts that already have a
                non-null urbanicity_code.
            srid: SRID for spatial operations (default 4326).

        Returns:
            Never returns; see Raises.

        Raises:
            NotImplementedError: Always. Deriving NCES locale codes from tract
                population and distance-to-UA produces wrong codes (issue
                #1443). Correct classification requires PL 94-171 / DHC
                population counts keyed by Urbanized-Area ID and 7-digit place
                GEOID, plus PCICBSA / OMB principal-city designations, which
                are not sourced here.
        """
        # #1443: fail loudly rather than persist approximate, wrong codes.
        raise NotImplementedError(
            "UrbanicityClassificationService cannot derive NCES locale codes "
            "(11-43) from tract population and distance to the nearest Urban "
            "Area: NCES City/Suburb classification is set by principal-city "
            "and Urbanized-Area membership and population, not by the "
            "population of the tract being classified or its distance to a UA "
            "(issue #1443). Required but unsourced: PL 94-171 / DHC population "
            "keyed by UA ID and 7-digit place GEOID, and PCICBSA / OMB "
            "principal-city designations. Use "
            "NCESLocaleClassifier.from_nces_boundaries() for years NCES "
            "publishes, or construct NCESLocaleClassifier directly with "
            "externally sourced populations and principal-city boundaries."
        )
