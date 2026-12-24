"""
Pydantic schema layer for geographic models.

Provides validation schemas that mirror the Django models but without geometry
(geometry handled via GeoDataFrame/WKT).  Designed for:
- API serialization/validation
- Data pipeline intermediate representations
- Round-trip conversion: GeoDataFrame ↔ Schema ↔ ORM

Usage:
    from siege_utilities.geo.schemas import StateSchema, CountySchema
    from siege_utilities.geo.schemas.converters import gdf_to_schemas, schemas_to_orm
"""

from .base import (
    TemporalGeographicFeatureSchema,
    TemporalBoundarySchema,
    CensusTIGERSchema,
)
from .boundaries import (
    StateSchema,
    CountySchema,
    TractSchema,
    BlockGroupSchema,
    BlockSchema,
    PlaceSchema,
    ZCTASchema,
    CongressionalDistrictSchema,
)
from .political import (
    StateLegislativeUpperSchema,
    StateLegislativeLowerSchema,
    VTDSchema,
    PrecinctSchema,
)
from .gadm import (
    GADMBoundarySchema,
    GADMCountrySchema,
    GADMAdmin1Schema,
    GADMAdmin2Schema,
    GADMAdmin3Schema,
    GADMAdmin4Schema,
    GADMAdmin5Schema,
)
from .education import (
    SchoolDistrictBaseSchema,
    SchoolDistrictElementarySchema,
    SchoolDistrictSecondarySchema,
    SchoolDistrictUnifiedSchema,
    NCESLocaleBoundarySchema,
    SchoolLocationSchema,
)
from .federal import (
    NLRBRegionSchema,
    FederalJudicialDistrictSchema,
)
from .intersections import (
    BoundaryIntersectionSchema,
    CountyCDIntersectionSchema,
    VTDCDIntersectionSchema,
    TractCDIntersectionSchema,
)
from .crosswalks import (
    TemporalCrosswalkSchema,
)
from .demographics import (
    DemographicVariableSchema,
    DemographicSnapshotSchema,
    DemographicTimeSeriesSchema,
)
from .redistricting import (
    RedistrictingPlanSchema,
    PlanDistrictSchema,
    DistrictDemographicsSchema,
    PrecinctElectionResultSchema,
)
from .temporal_political import (
    CongressionalTermSchema,
    SeatSchema,
    StateElectionCalendarSchema,
)
from .temporal_events import (
    RaceSchema,
    RaceEventSchema,
    SpatioTemporalEventSchema,
    ReturnSnapshotSchema,
)
from .converters import (
    gdf_to_schemas,
    schemas_to_gdf,
    schemas_to_orm,
    orm_to_gdf,
)

__all__ = [
    "BlockGroupSchema",
    "BlockSchema",
    "BoundaryIntersectionSchema",
    "CensusTIGERSchema",
    "CongressionalDistrictSchema",
    "CongressionalTermSchema",
    "CountyCDIntersectionSchema",
    "CountySchema",
    "DemographicSnapshotSchema",
    "DemographicTimeSeriesSchema",
    "DemographicVariableSchema",
    "DistrictDemographicsSchema",
    "FederalJudicialDistrictSchema",
    "GADMAdmin1Schema",
    "GADMAdmin2Schema",
    "GADMAdmin3Schema",
    "GADMAdmin4Schema",
    "GADMAdmin5Schema",
    "GADMBoundarySchema",
    "GADMCountrySchema",
    "NCESLocaleBoundarySchema",
    "NLRBRegionSchema",
    "PlaceSchema",
    "PlanDistrictSchema",
    "PrecinctElectionResultSchema",
    "PrecinctSchema",
    "RaceEventSchema",
    "RaceSchema",
    "RedistrictingPlanSchema",
    "ReturnSnapshotSchema",
    "SchoolDistrictBaseSchema",
    "SchoolDistrictElementarySchema",
    "SchoolDistrictSecondarySchema",
    "SchoolDistrictUnifiedSchema",
    "SchoolLocationSchema",
    "SeatSchema",
    "SpatioTemporalEventSchema",
    "StateElectionCalendarSchema",
    "StateLegislativeLowerSchema",
    "StateLegislativeUpperSchema",
    "StateSchema",
    "TemporalBoundarySchema",
    "TemporalCrosswalkSchema",
    "TemporalGeographicFeatureSchema",
    "TractCDIntersectionSchema",
    "TractSchema",
    "VTDCDIntersectionSchema",
    "VTDSchema",
    "ZCTASchema",
    "gdf_to_schemas",
    "orm_to_gdf",
    "schemas_to_gdf",
    "schemas_to_orm",
]
