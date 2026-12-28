"""SOQL date and dateTime literals are unquoted; non-finite numbers raise (#1430)."""

import math
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from siege_utilities.connectors.salesforce import SalesforceConnector, SOQLQuery

UTC = timezone.utc
CENTRAL = timezone(timedelta(hours=-6))


def test_issue_probe_renders_unquoted_date_and_datetime():
    soql = (
        SOQLQuery().select("Id").from_("Contact")
        .where("LastModifiedDate", gt=datetime(2024, 1, 1, tzinfo=UTC))
        .where("CloseDate", lte=date(2024, 3, 31))
        .build()
    )
    assert soql == (
        "SELECT Id FROM Contact "
        "WHERE LastModifiedDate > 2024-01-01T00:00:00Z AND CloseDate <= 2024-03-31"
    )


def test_offset_datetime_is_converted_to_utc():
    soql = SOQLQuery().select("Id").from_("Contact").where(
        "LastModifiedDate", gte=datetime(2024, 1, 1, 6, 30, tzinfo=CENTRAL)).build()
    assert soql.endswith("LastModifiedDate >= 2024-01-01T12:30:00Z")


def test_fractional_seconds_are_dropped():
    soql = SOQLQuery().select("Id").from_("Contact").where(
        "LastModifiedDate", gt=datetime(2024, 1, 1, 0, 0, 5, 750000, tzinfo=UTC)).build()
    assert soql.endswith("LastModifiedDate > 2024-01-01T00:00:05Z")


def test_aware_pandas_timestamp_renders_like_a_datetime():
    soql = SOQLQuery().select("Id").from_("Contact").where(
        "LastModifiedDate", gt=pd.Timestamp("2024-01-01T00:00:00", tz="UTC")).build()
    assert soql.endswith("LastModifiedDate > 2024-01-01T00:00:00Z")


def test_date_and_datetime_in_lists_are_unquoted():
    soql = SOQLQuery().select("Id").from_("Opportunity").where(
        "CloseDate", in_=[date(2024, 3, 31), date(2024, 6, 30)]).build()
    assert soql.endswith("CloseDate IN (2024-03-31, 2024-06-30)")


@pytest.mark.parametrize("value", [datetime(2024, 1, 1), pd.Timestamp("2024-01-01"), pd.NaT])
def test_naive_datetime_raises_in_the_fluent_builder(value):
    with pytest.raises(ValueError, match="naive"):
        SOQLQuery().select("Id").from_("Contact").where("LastModifiedDate", gt=value).build()


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_float_raises_in_the_fluent_builder(value):
    with pytest.raises(ValueError, match="non-finite"):
        SOQLQuery().select("Id").from_("Opportunity").where("Amount", gt=value).build()


# --- get_objects(filters=...) uses _soql_condition -------------------------


def test_condition_renders_unquoted_datetime_and_date():
    cond = SalesforceConnector._soql_condition
    assert cond("LastModifiedDate", datetime(2024, 1, 1, tzinfo=UTC)) == (
        "LastModifiedDate = 2024-01-01T00:00:00Z")
    assert cond("CloseDate", date(2024, 3, 31)) == "CloseDate = 2024-03-31"
    assert cond("CloseDate", [date(2024, 3, 31), date(2024, 6, 30)]) == (
        "CloseDate IN (2024-03-31, 2024-06-30)")


def test_condition_rejects_naive_datetime_and_non_finite_numbers():
    cond = SalesforceConnector._soql_condition
    with pytest.raises(ValueError, match="naive"):
        cond("LastModifiedDate", datetime(2024, 1, 1))
    with pytest.raises(ValueError, match="non-finite"):
        cond("Amount", math.nan)
    with pytest.raises(ValueError, match="non-finite"):
        cond("Amount", [1.0, math.inf])


def test_strings_and_numbers_are_unchanged():
    cond = SalesforceConnector._soql_condition
    assert cond("Name", "O'Brien") == "Name = 'O\\'Brien'"
    assert cond("Amount", 1.5) == "Amount = 1.5"
    assert cond("Name", ["a", "b"]) == "Name IN ('a', 'b')"
    soql = SOQLQuery().select("Id").from_("Contact").where("Name", eq="2024-01-01").build()
    assert soql.endswith("Name = '2024-01-01'")  # a string stays a quoted string


def test_soql_where_is_null_true_and_false_render_distinct_null_checks():
    """where(is_null=True/False) must render '= null' vs '!= null' (#2656
    mutation survivor: the ``is_null is True`` guard degraded to ``is False``
    undetected — the SOQL builder tests exercised eq/gt/comparison but never the
    null-check branch at all)."""
    true_q = SOQLQuery().select("Id").from_("Contact").where("Email", is_null=True).build()
    false_q = SOQLQuery().select("Id").from_("Contact").where("Email", is_null=False).build()
    assert "Email = null" in true_q
    assert "Email != null" not in true_q
    assert "Email != null" in false_q
    assert "Email = null" not in false_q
