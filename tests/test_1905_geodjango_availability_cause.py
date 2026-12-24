"""The GeoDjango-availability probe must surface its cause (#1905).

A missing GDAL C library raises ImproperlyConfigured on the GeoDjango import;
the availability check used to swallow it and _check_dependencies then pointed
users at the database instead of GDAL. The cause must be logged and named.
"""

import importlib

import pytest

django = pytest.importorskip("django")

from siege_utilities.geo import django as geo_django  # noqa: E402


def test_probe_logs_and_returns_cause_on_improperly_configured(monkeypatch, caplog):
    from django.core.exceptions import ImproperlyConfigured

    boom = ImproperlyConfigured("Could not find the GDAL library")

    def _raise(name):
        raise boom

    monkeypatch.setattr(geo_django.importlib, "import_module", _raise)
    monkeypatch.setattr(geo_django, "_django_available", True)

    with caplog.at_level("WARNING"):
        available, reason = geo_django._probe_gis_available()

    assert available is False
    assert reason is boom
    assert any(
        "GeoDjango unavailable" in r.message and "ImproperlyConfigured" in r.message
        for r in caplog.records
    ), "expected a WARNING naming the exception type"


def test_probe_returns_true_when_import_succeeds(monkeypatch):
    monkeypatch.setattr(geo_django.importlib, "import_module", lambda name: object())
    monkeypatch.setattr(geo_django, "_django_available", True)
    available, reason = geo_django._probe_gis_available()
    assert available is True
    assert reason is None


def test_check_dependencies_names_the_real_cause(monkeypatch):
    from django.core.exceptions import ImproperlyConfigured

    boom = ImproperlyConfigured("Could not find the GDAL library")
    monkeypatch.setattr(geo_django, "_django_available", True)
    monkeypatch.setattr(geo_django, "_gis_available", False)
    monkeypatch.setattr(geo_django, "_gis_unavailable_reason", boom)

    with pytest.raises(ImportError) as ei:
        geo_django._check_dependencies()

    # The message names GDAL (the real cause), not just the database, and the
    # original exception is chained.
    assert "GDAL" in str(ei.value)
    assert "ImproperlyConfigured" in str(ei.value)
    assert ei.value.__cause__ is boom


def test_check_dependencies_without_reason_keeps_base_message(monkeypatch):
    """No recorded reason -> the original behaviour is unchanged (#1889)."""
    monkeypatch.setattr(geo_django, "_django_available", True)
    monkeypatch.setattr(geo_django, "_gis_available", False)
    monkeypatch.setattr(geo_django, "_gis_unavailable_reason", None)

    with pytest.raises(ImportError) as ei:
        geo_django._check_dependencies()
    assert "spatial database" in str(ei.value)
    assert ei.value.__cause__ is None
