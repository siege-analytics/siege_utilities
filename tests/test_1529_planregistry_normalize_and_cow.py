"""Regression tests for #1529.

Two problems in the plan registry:

1. ``register_plan`` appended to and then sorted **in place** the same list
   object that lock-free readers use, so a concurrent reader could observe the
   list mid-sort ("appears empty") and raise a spurious ``PlanResolutionError``.
   The fix is copy-on-write: writers build a new sorted list and swap it in.

2. Keys and district ids were compared verbatim: ``("1", "CD")`` missed a plan
   registered as ``("01", "cd")``, and ``plan.district("07")`` missed a district
   stored as ``"7"``. ``resolve_district_at_date`` also ignored the district's
   own ``covers_date``.

Expected values are derived by hand from the normalization rules and the dated
fixtures below.
"""

from __future__ import annotations

import datetime as _dt
import threading

import pytest

from siege_utilities.geo.plans import (
    PlanAuthority,
    PlanDistrict,
    PlanRegistry,
    RedistrictingPlan,
)
from siege_utilities.geo.plans.registry import PlanResolutionError
from siege_utilities.geo.plans.models import normalize_district_id


# District specs are (district_id, effective_from, effective_to); the plan
# stamps its own name/state/type onto each so the model's consistency check
# passes (districts must match their plan).
def _dspec(did, start, end):
    return (did, start, end)


def _plan(name, start, end, district_specs, state="01", dtype="cd"):
    districts = tuple(
        PlanDistrict(
            state_fips=state,
            district_type=dtype,
            district_id=did,
            plan_name=name,
            authority=PlanAuthority.LEGISLATURE,
            effective_from=dstart,
            effective_to=dend,
        )
        for (did, dstart, dend) in district_specs
    )
    return RedistrictingPlan(
        plan_name=name,
        state_fips=state,
        district_type=dtype,
        authority=PlanAuthority.LEGISLATURE,
        effective_from=start,
        effective_to=end,
        districts=districts,
    )


# --- normalize_district_id -----------------------------------------------

@pytest.mark.parametrize(
    "raw,expected",
    [("7", "7"), ("07", "7"), ("007", "7"), (" 07 ", "7"),
     ("0", "0"), ("00", "0"), ("at-large", "at-large")],
)
def test_normalize_district_id(raw, expected):
    assert normalize_district_id(raw) == expected


# --- key normalization ----------------------------------------------------

def test_lookup_normalizes_state_fips_and_district_type():
    # Registered with an unpadded fips and upper-case type.
    start = _dt.date(2022, 1, 1)
    p = _plan("P", start, None, [_dspec("7", start, None)],
              state="1", dtype="CD")
    r = PlanRegistry()
    r.register_plan(p)
    # Looked up with the padded / lower-cased spelling.
    assert [x.plan_name for x in r.plans_for_state("01", "cd")] == ["P"]
    resolved = r.resolve_plan_at_date("01", "cd", _dt.date(2022, 6, 1))
    assert resolved.plan_name == "P"


def test_register_padded_lookup_unpadded():
    start = _dt.date(2022, 1, 1)
    p = _plan("P", start, None, [_dspec("7", start, None)], state="01", dtype="cd")
    r = PlanRegistry()
    r.register_plan(p)
    assert [x.plan_name for x in r.plans_for_state("1", "CD")] == ["P"]


# --- district id normalization -------------------------------------------

def test_plan_district_matches_zero_padded_id():
    start = _dt.date(2022, 1, 1)
    p = _plan("P", start, None, [_dspec("7", start, None)])
    # Stored as "7"; TIGER-style "07" must find it, and vice versa.
    assert p.district("07").district_id == "7"
    assert p.district("7").district_id == "7"
    assert p.district("nonexistent") is None


def test_resolve_district_at_date_normalizes_id():
    start = _dt.date(2022, 1, 1)
    p = _plan("P", start, None, [_dspec("7", start, None)])
    r = PlanRegistry()
    r.register_plan(p)
    d = r.resolve_district_at_date("1", "cd", "07", _dt.date(2022, 6, 1))
    assert d.district_id == "7"


# --- resolve_district_at_date consults the district's own covers_date -----

def test_resolve_district_picks_the_row_covering_the_date():
    # One plan, two rows for district 7 across a mid-plan change.
    plan_start = _dt.date(2022, 1, 1)
    early = _dspec("7", _dt.date(2022, 1, 1), _dt.date(2022, 6, 30))
    late = _dspec("7", _dt.date(2022, 7, 1), None)
    p = _plan("P", plan_start, None, [early, late])
    r = PlanRegistry()
    r.register_plan(p)

    d_early = r.resolve_district_at_date("01", "cd", "7", _dt.date(2022, 3, 1))
    assert d_early.effective_to == _dt.date(2022, 6, 30)
    d_late = r.resolve_district_at_date("01", "cd", "7", _dt.date(2022, 9, 1))
    assert d_late.effective_to is None


def test_resolve_district_raises_when_no_row_covers_the_date():
    # District 7 exists but only from mid-2022; a spring date is not covered.
    p = _plan("P", _dt.date(2022, 1, 1), None,
              [_dspec("7", _dt.date(2022, 7, 1), None)])
    r = PlanRegistry()
    r.register_plan(p)
    with pytest.raises(PlanResolutionError, match="none of its rows covers"):
        r.resolve_district_at_date("01", "cd", "7", _dt.date(2022, 3, 1))


def test_resolve_district_unknown_id_still_raises_contains_no_district():
    p = _plan("P", _dt.date(2022, 1, 1), None,
              [_dspec("7", _dt.date(2022, 1, 1), None)])
    r = PlanRegistry()
    r.register_plan(p)
    with pytest.raises(PlanResolutionError, match="contains no district"):
        r.resolve_district_at_date("01", "cd", "99", _dt.date(2022, 6, 1))


# --- copy-on-write: the published list is never mutated in place ----------

def test_register_plan_is_copy_on_write():
    start = _dt.date(2022, 1, 1)
    r = PlanRegistry()
    r.register_plan(_plan("P1", start, _dt.date(2022, 6, 30),
                          [_dspec("7", start, _dt.date(2022, 6, 30))]))
    key = ("01", "cd")
    internal_first = r._plans[key]
    assert [p.plan_name for p in internal_first] == ["P1"]

    r.register_plan(_plan("P2", _dt.date(2022, 7, 1), None,
                          [_dspec("7", _dt.date(2022, 7, 1), None)]))
    internal_second = r._plans[key]

    # The second registration swapped in a NEW list object (copy-on-write)
    # rather than appending to / re-sorting the first list in place.
    assert internal_first is not internal_second
    assert [p.plan_name for p in internal_first] == ["P1"]  # untouched
    assert [p.plan_name for p in internal_second] == ["P1", "P2"]


def test_concurrent_register_and_resolve_never_spuriously_misses():
    # A reader resolving an always-present plan must never get a spurious
    # PlanResolutionError while other threads register plans into the same key.
    start = _dt.date(2020, 1, 1)
    r = PlanRegistry()
    present = _plan("ALWAYS", start, None, [_dspec("1", start, None)])
    r.register_plan(present)

    errors: list[Exception] = []
    stop = threading.Event()

    def writer(i):
        base = _dt.date(2000 + i % 20, 1, 1)
        try:
            for _ in range(50):
                if stop.is_set():
                    return
                r.register_plan(
                    _plan(f"P{i}", base, base, [_dspec("1", base, base)])
                )
        except Exception as exc:  # pragma: no cover - defensive
            errors.append(exc)

    def reader():
        try:
            for _ in range(500):
                if stop.is_set():
                    return
                r.resolve_plan_at_date("01", "cd", _dt.date(2020, 6, 1),
                                       strict=False)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    threads += [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stop.set()

    assert errors == [], f"concurrent access raised: {errors!r}"
