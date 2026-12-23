"""Regressions for siege#1857 — computed fields in redacted exports.

``_strip_sensitive_fields`` iterated ``model_fields`` only and never
``model_computed_fields``, so every ``@computed_field`` vanished from
``to_dict(exclude_sensitive=True)`` output even though the ordinary
``model_dump()`` path (exclude_sensitive=False) emits them. Public computed
output must survive redaction; sensitive computed output must still be redacted.
"""

from pydantic import computed_field

from siege_utilities.config.models.person import Person


class _ComputedPerson(Person):
    @computed_field
    @property
    def display_label(self) -> str:
        return f"{self.person_id}:{self.name}"

    @computed_field  # name floor should classify this as sensitive
    @property
    def api_token(self) -> str:
        return "SECRET-should-not-leak"

    @computed_field(json_schema_extra={"sensitive": False})  # explicitly public
    @property
    def token_kind(self) -> str:
        return "bearer"


def _person() -> _ComputedPerson:
    return _ComputedPerson(person_id="p1", name="Ada", email="ada@example.com")


def test_public_computed_field_survives_redaction():
    data = _person().to_dict(exclude_sensitive=True)
    assert "display_label" in data
    assert data["display_label"] == "p1:Ada"


def test_sensitive_named_computed_field_is_redacted():
    data = _person().to_dict(exclude_sensitive=True)
    assert "api_token" in data
    assert data["api_token"] != "SECRET-should-not-leak"


def test_explicitly_public_computed_field_kept_despite_name():
    data = _person().to_dict(exclude_sensitive=True)
    assert data["token_kind"] == "bearer"


def test_redacted_matches_full_export_for_public_computed_fields():
    p = _person()
    full = p.to_dict(exclude_sensitive=False)
    redacted = p.to_dict(exclude_sensitive=True)
    # The non-sensitive computed field is identical across both surfaces.
    assert full["display_label"] == redacted["display_label"]
