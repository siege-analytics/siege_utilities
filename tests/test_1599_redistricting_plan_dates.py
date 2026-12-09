"""Redistricting plans loaded from RDH resolve by date (#1599).

Uses the real ORM, manager and loader against PostGIS, with RDH data mocked:

1. ``load_enacted_plan(..., effective_from=...)`` stores the start date, so
   ``RedistrictingPlan.objects.for_date`` returns the plan.
2. A new proposed or alternative plan starts as "proposed", and migration
   0021 corrects rows that the 0009 backfill made "enacted".
3. A remap with a later effective date is a new plan row that closes the one
   it replaces; reloads remove districts that are not in the new file.
4. Demographic values are native Python types, so JSONField can store them.
"""
import datetime
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

gpd = pytest.importorskip("geopandas")
pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("django")

from shapely.geometry import box  # noqa: E402

try:
    from django.core.exceptions import ImproperlyConfigured
except ImportError:  # pragma: no cover - django is required above
    ImproperlyConfigured = ImportError
try:
    from siege_utilities.geo.django.services import rdh_loader
    from siege_utilities.geo.django.services.rdh_loader import RDHLoaderService
    from siege_utilities.geo.django.models.redistricting import (
        DistrictDemographics,
        RedistrictingPlan,
    )
    from siege_utilities.geo.providers import redistricting_data_hub as rdh

    HAS_GDAL = True
except (ImportError, ImproperlyConfigured, OSError):
    HAS_GDAL = False

pytestmark = [
    pytest.mark.requires_gdal,
    pytest.mark.skipif(not HAS_GDAL, reason="GeoDjango/GDAL not available"),
]

LOADER_LOG = "siege_utilities.geo.django.services.rdh_loader"
D2022 = datetime.date(2022, 1, 1)
D2023 = datetime.date(2023, 10, 5)


def _plan_frame(*districts):
    return gpd.GeoDataFrame(
        {
            "GEOID": [f"01{d:02d}" for d in districts],
            "DISTRICT": [str(d) for d in districts],
        },
        geometry=[box(i, 0, i + 1, 1) for i, _ in enumerate(districts)],
        crs="EPSG:4326",
    )


@pytest.fixture
def loader(monkeypatch):
    frames = {}

    def fetch_enacted_plan(state, chamber="congress", year=None, client=None):
        return frames["current"]

    monkeypatch.setattr(rdh, "fetch_enacted_plan", fetch_enacted_plan)

    def load(*districts, chamber="congress", **kwargs):
        frames["current"] = _plan_frame(*districts)
        return RDHLoaderService(client=MagicMock()).load_enacted_plan(
            "AL", chamber, 2020, **kwargs,
        )
    return load


def _districts(plan):
    return sorted(plan.districts.values_list("district_number", flat=True))


# --- 4. JSON-native values (no database) ------------------------------------------

def test_numpy_scalars_become_native_python_types():
    # Looked up at call time so the module still collects on a tree without it.
    json_native = getattr(rdh_loader, "_json_native")
    row = pd.DataFrame({"GEOID": ["0101"], "TOTPOP": [120], "SHARE": [0.25],
                        "FLAG": [True], "NAME": ["x"]}).iloc[0]
    values = {col: json_native(row[col]) for col in ("TOTPOP", "SHARE", "FLAG", "NAME")}
    assert type(values["TOTPOP"]) is int and values["TOTPOP"] == 120
    assert type(values["SHARE"]) is float
    assert type(values["FLAG"]) is bool
    assert values["NAME"] == "x"
    json.dumps(values)  # raised TypeError for numpy.int64 before #1599


# --- 1. for_date after a load --------------------------------------------------------

@pytest.mark.postgis
@pytest.mark.django_db
def test_for_date_returns_a_plan_loaded_with_an_effective_date(loader):
    plan = loader(1, 2, effective_from=D2022, enacted_date=datetime.date(2021, 11, 4))
    assert plan.effective_from == D2022
    assert plan.enacted_date == datetime.date(2021, 11, 4)
    found = RedistrictingPlan.objects.for_date("01", "congress", datetime.date(2024, 6, 1))
    assert found is not None and found.pk == plan.pk
    assert RedistrictingPlan.objects.for_date("01", "congress", datetime.date(2021, 6, 1)) is None


@pytest.mark.postgis
@pytest.mark.django_db
def test_load_without_an_effective_date_warns_and_is_not_resolvable(loader, caplog):
    with caplog.at_level(logging.WARNING, logger=LOADER_LOG):
        plan = loader(1, 2)
    assert plan.effective_from is None
    assert any("effective_from" in r.getMessage() for r in caplog.records)
    assert RedistrictingPlan.objects.for_date("01", "congress", datetime.date(2024, 6, 1)) is None


# --- 3. remaps and reloads --------------------------------------------------------

@pytest.mark.postgis
@pytest.mark.django_db
def test_remap_is_a_new_plan_that_closes_the_one_it_replaces(loader):
    original = loader(1, 2, 3, effective_from=D2022)
    remap = loader(1, 2, 4, effective_from=D2023)
    original.refresh_from_db()

    assert original.pk != remap.pk
    assert original.effective_to == D2023 - datetime.timedelta(days=1)
    assert original.superseded_by_id == remap.pk
    assert original.plan_status == "enacted"
    assert remap.effective_to is None
    assert _districts(original) == ["1", "2", "3"]
    assert _districts(remap) == ["1", "2", "4"]

    by_date = RedistrictingPlan.objects.for_date
    assert by_date("01", "congress", datetime.date(2022, 6, 1)).pk == original.pk
    assert by_date("01", "congress", datetime.date(2024, 6, 1)).pk == remap.pk
    assert list(RedistrictingPlan.objects.active()) == [remap]


@pytest.mark.postgis
@pytest.mark.django_db
def test_loading_an_older_plan_after_its_remap_closes_the_older_plan(loader):
    remap = loader(1, 2, 4, effective_from=D2023)
    original = loader(1, 2, 3, effective_from=D2022)
    remap.refresh_from_db()
    assert original.effective_to == D2023 - datetime.timedelta(days=1)
    assert original.superseded_by_id == remap.pk
    assert remap.effective_to is None


@pytest.mark.postgis
@pytest.mark.django_db
def test_reload_of_the_same_plan_updates_it_and_removes_missing_districts(loader):
    first = loader(1, 2, 3, effective_from=D2022)
    again = loader(1, 2, effective_from=D2022)
    assert again.pk == first.pk
    assert RedistrictingPlan.objects.count() == 1
    assert _districts(again) == ["1", "2"]


@pytest.mark.postgis
@pytest.mark.django_db
def test_district_cleanup_never_touches_another_plans_districts(loader):
    # Other plans with the district numbers the reload drops: a different chamber
    # and an earlier date of the same chamber. Neither may lose a district.
    senate = loader(1, 2, 3, chamber="state_senate", effective_from=D2022)
    older = loader(1, 2, 3, effective_from=D2022)
    current = loader(1, 2, 3, effective_from=D2023)

    loader(1, effective_from=D2023)  # reload of the current plan drops 2 and 3

    assert _districts(current) == ["1"]
    assert _districts(older) == ["1", "2", "3"]
    assert _districts(senate) == ["1", "2", "3"]


# Without effective_from, so these reach their assertions on a tree without
# the new keyword and fail there for the defect itself.

@pytest.mark.postgis
@pytest.mark.django_db
def test_undated_reload_removes_districts_missing_from_the_new_file(loader):
    loader(1, 2, 3)
    plan = loader(1, 2)
    assert RedistrictingPlan.objects.count() == 1
    assert _districts(plan) == ["1", "2"]


@pytest.mark.postgis
@pytest.mark.django_db
def test_undated_reload_never_touches_another_plans_districts(loader):
    senate = loader(1, 2, 3, chamber="state_senate")
    loader(1, 2, 3)
    congress = loader(1)
    assert _districts(congress) == ["1"]
    assert _districts(senate) == ["1", "2", "3"]


@pytest.mark.postgis
@pytest.mark.django_db
def test_csv_demographics_on_an_undated_plan_store_native_values(loader, monkeypatch):
    plan = loader(1, 2)
    census = pd.DataFrame({"GEOID": ["0101", "0102"], "TOTPOP": [700, 650],
                           "NAME": ["one", "two"]})
    monkeypatch.setattr(rdh, "fetch_demographic_summary", lambda *a, **k: census)

    result = RDHLoaderService(client=MagicMock()).load_demographics_for_plan(plan, acs_year=2022)

    assert result.success, result.errors
    stored = DistrictDemographics.objects.get(district__geoid="0101", year=2022)
    assert stored.values == {"TOTPOP": 700, "NAME": "one"}


@pytest.mark.postgis
@pytest.mark.django_db
def test_spatial_demographics_on_an_undated_plan_store_native_values(loader, monkeypatch):
    plan = loader(1, 2)
    profile = pd.DataFrame({
        "geoid": ["0101", "0102"],
        "TOTPOP": np.array([700, 650], dtype="int64"),
        "SHARE": np.array([0.25, 0.5], dtype="float64"),
    })
    monkeypatch.setattr(rdh, "demographic_profile", lambda *a, **k: profile)
    census = gpd.GeoDataFrame({"TOTPOP": [1]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:4326")

    result = RDHLoaderService(client=MagicMock()).load_demographics_for_plan(
        plan, acs_year=2022, census_gdf=census,
    )

    assert result.success, result.errors
    stored = DistrictDemographics.objects.get(district__geoid="0102", year=2022)
    assert stored.values == {"TOTPOP": 650, "SHARE": 0.5}


@pytest.mark.postgis
@pytest.mark.django_db
def test_first_dated_load_adopts_the_undated_row(loader):
    undated = loader(1, 2)
    dated = loader(1, 2, effective_from=D2022)
    assert dated.pk == undated.pk
    assert RedistrictingPlan.objects.count() == 1
    assert dated.plan_name == "AL_congress_2020_enacted_20220101"


# --- 2. status follows plan type ---------------------------------------------------

def _new_plan(**fields):
    base = dict(state_fips="01", chamber="congress", cycle_year=2020, num_districts=7)
    base.update(fields)
    return RedistrictingPlan.objects.create(**base)


@pytest.mark.postgis
@pytest.mark.django_db
@pytest.mark.parametrize("plan_type, expected", [
    ("proposed", "proposed"), ("alternative", "proposed"),
    ("enacted", "enacted"), ("court_ordered", "enacted"), ("commission", "enacted"),
])
def test_new_plan_status_follows_plan_type(plan_type, expected):
    assert _new_plan(plan_name=plan_type, plan_type=plan_type).plan_status == expected


@pytest.mark.postgis
@pytest.mark.django_db
def test_an_explicit_status_on_a_proposed_plan_is_kept():
    plan = _new_plan(plan_name="p", plan_type="proposed", plan_status="rejected")
    assert plan.plan_status == "rejected"


@pytest.mark.postgis
@pytest.mark.django_db
def test_migration_0021_corrects_only_backfilled_unadopted_plans():
    import importlib

    from django.apps import apps
    from django.db import connection

    migration = importlib.import_module(
        "siege_utilities.geo.django.migrations.0021_redistrictingplan_status_from_type"
    )
    # Predicate: plan_status = 'enacted' AND plan_type IN ('proposed', 'alternative').
    rows = {
        # Matching rows (re-created below as the 0009 backfill left them).
        "proposed": _new_plan(plan_name="a", plan_type="proposed"),
        "alternative": _new_plan(plan_name="b", plan_type="alternative"),
        # Non-matching: adopted types that are enacted.
        "enacted": _new_plan(plan_name="c", plan_type="enacted"),
        "court": _new_plan(plan_name="d", plan_type="court_ordered"),
        "commission": _new_plan(plan_name="e", plan_type="commission"),
        # Non-matching: unadopted types with a status other than enacted.
        "challenged": _new_plan(plan_name="f", plan_type="proposed", plan_status="challenged"),
        "rejected": _new_plan(plan_name="g", plan_type="alternative", plan_status="rejected"),
        # Non-matching: adopted type with a non-enacted status.
        "invalidated": _new_plan(plan_name="h", plan_type="enacted", plan_status="invalidated"),
    }
    RedistrictingPlan.objects.filter(plan_name__in=["a", "b"]).update(plan_status="enacted")
    before = {key: RedistrictingPlan.objects.get(pk=row.pk) for key, row in rows.items()}

    migration.status_from_type(apps, SimpleNamespace(connection=connection))

    after = {key: RedistrictingPlan.objects.get(pk=row.pk) for key, row in rows.items()}
    assert {key: plan.plan_status for key, plan in after.items()} == {
        "proposed": "proposed", "alternative": "proposed",
        "enacted": "enacted", "court": "enacted", "commission": "enacted",
        "challenged": "challenged", "rejected": "rejected", "invalidated": "invalidated",
    }
    # Only plan_status changed, and only on the two matching rows.
    for key in rows:
        assert after[key].plan_type == before[key].plan_type
        if key not in ("proposed", "alternative"):
            assert after[key].updated_at == before[key].updated_at


# --- 4. JSON-native values through the CSV demographics path -------------------------

@pytest.mark.postgis
@pytest.mark.django_db
def test_csv_demographics_store_native_values(loader, monkeypatch):
    plan = loader(1, 2, effective_from=D2022)
    census = pd.DataFrame({"GEOID": ["0101", "0102"], "TOTPOP": [700, 650],
                           "NAME": ["one", "two"]})
    monkeypatch.setattr(rdh, "fetch_demographic_summary", lambda *a, **k: census)

    result = RDHLoaderService(client=MagicMock()).load_demographics_for_plan(plan, acs_year=2022)

    assert result.success, result.errors
    stored = DistrictDemographics.objects.get(district__geoid="0101", year=2022)
    assert stored.values == {"TOTPOP": 700, "NAME": "one"}


@pytest.mark.postgis
@pytest.mark.django_db
def test_spatial_demographics_store_native_values(loader, monkeypatch):
    plan = loader(1, 2, effective_from=D2022)
    profile = pd.DataFrame({
        "geoid": ["0101", "0102"],
        "TOTPOP": np.array([700, 650], dtype="int64"),
        "SHARE": np.array([0.25, 0.5], dtype="float64"),
    })
    monkeypatch.setattr(rdh, "demographic_profile", lambda *a, **k: profile)
    census = gpd.GeoDataFrame({"TOTPOP": [1]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:4326")

    result = RDHLoaderService(client=MagicMock()).load_demographics_for_plan(
        plan, acs_year=2022, census_gdf=census,
    )

    assert result.success, result.errors
    stored = DistrictDemographics.objects.get(district__geoid="0102", year=2022)
    assert stored.values == {"TOTPOP": 650, "SHARE": 0.5}
