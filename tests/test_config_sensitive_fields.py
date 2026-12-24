"""Guard the sensitivity declarations on every config model field.

Two invariants are enforced over every config model field whose name or alias
is classified secret-like:

1. Export safety (``test_config_secret_fields_marked``): the field carries a
   ``{"sensitive": True}`` marker (or is allowlisted as a non-secret
   reference), so export redaction covers it.
2. Repr/str/log safety (``test_config_secret_fields_repr_safe``, #1856): the
   field is also hidden on the ``repr``/``str``/logging surface, which the
   export marker does NOT cover. A ``{"sensitive": True}`` marker on a plain
   ``str`` field still prints verbatim in ``repr(model)``; only a
   ``SecretStr``/``SecretBytes`` type (pydantic masks these in repr) or an
   explicit ``repr=False`` is repr-safe. Policy: any field storing an actual
   secret value MUST be typed ``SecretStr``/``SecretBytes`` (or set
   ``repr=False``); a plain ``str`` field with a secret-shaped name/alias is a
   bug. Secret-store references, credential containers, and plain settings are
   not secret values and stay allowlisted in ``_NON_SECRET_FIELDS``.
"""

import importlib
import inspect
import pkgutil
import re
import typing

from pydantic import BaseModel, Field, SecretBytes, SecretStr, create_model
import pytest

import siege_utilities.config.models as models
from siege_utilities.config.models import actor_types
from siege_utilities.config.models._sensitivity import field_has_sensitive_name
from tests.sensitive_field_cases import PUBLIC_NAMES, SECRET_NAMES


_NON_SECRET_FIELDS = frozenset({
    ("User", "source_credentials"),  # Container of secret-store references.
    ("Collaborator", "restricted_credentials"),  # Credential names.
    ("Collaboration", "shared_credentials"),  # Credential names.
    ("DataSource", "auth_required"),  # Boolean setting.
    ("DatabaseConnection", "connection_timeout"),  # Timeout in seconds.
    ("Person", "credentials"),  # Container; nested credential fields are walked.
    ("OnePasswordCredential", "credential_name"),  # Secret-store reference.
    ("SourceCredential", "credential_ref"),  # Secret-store reference.
    ("Person", "onepassword_credentials"),  # References, not stored credentials.
    ("GoogleAccount", "token_file"),  # Path to a token file, not its contents.
    ("OAuthIntegration", "token_type"),  # Authentication scheme, e.g. Bearer.
})


def _assert_config_secret_fields_marked() -> None:
    missing = []
    for module_info in pkgutil.iter_modules(models.__path__):
        module = importlib.import_module(f"{models.__name__}.{module_info.name}")
        for _, model in inspect.getmembers(module, inspect.isclass):
            if not issubclass(model, BaseModel) or model.__module__ != module.__name__:
                continue
            for name, field in model.model_fields.items():
                if not field_has_sensitive_name(name, field):
                    continue
                metadata = field.json_schema_extra
                marked = isinstance(metadata, dict) and metadata.get("sensitive") is True
                allowlisted = (
                    isinstance(metadata, dict) and metadata.get("sensitive") is False
                    and any((base.__name__, name) in _NON_SECRET_FIELDS for base in model.__mro__)
                )
                if not marked and not allowlisted:
                    missing.append(f"{model.__name__}.{name}")
    assert not missing, "Secret-like fields need sensitivity markers: " + ", ".join(sorted(missing))


def test_config_secret_fields_marked() -> None:
    """New modules/classes are discovered automatically, with no model list."""
    _assert_config_secret_fields_marked()


def _field_is_repr_safe(field) -> bool:
    """A field is repr-safe if pydantic masks or omits it from repr/str.

    ``SecretStr``/``SecretBytes`` (including ``Optional[...]``/``Union[...]``
    wrappers) print as ``'**********'``; ``repr=False`` drops the field from the
    model repr entirely. A plain ``str`` is neither and prints verbatim.
    """
    if field.repr is False:
        return True
    annotation = field.annotation
    candidates = {annotation, *typing.get_args(annotation)}
    for arg in list(candidates):
        candidates |= set(typing.get_args(arg))
    return any(candidate in (SecretStr, SecretBytes) for candidate in candidates)


def _assert_config_secret_fields_repr_safe() -> None:
    """Every secret-named field must be hidden on the repr/str/log surface (#1856)."""
    leaking = []
    for module_info in pkgutil.iter_modules(models.__path__):
        module = importlib.import_module(f"{models.__name__}.{module_info.name}")
        for _, model in inspect.getmembers(module, inspect.isclass):
            if not issubclass(model, BaseModel) or model.__module__ != module.__name__:
                continue
            for name, field in model.model_fields.items():
                if not field_has_sensitive_name(name, field):
                    continue
                if _field_is_repr_safe(field):
                    continue
                metadata = field.json_schema_extra
                allowlisted = (
                    isinstance(metadata, dict) and metadata.get("sensitive") is False
                    and any((base.__name__, name) in _NON_SECRET_FIELDS for base in model.__mro__)
                )
                if not allowlisted:
                    leaking.append(f"{model.__name__}.{name}")
    assert not leaking, (
        "Secret-like fields print verbatim in repr/str/log; type them SecretStr/"
        "SecretBytes or set repr=False: " + ", ".join(sorted(leaking))
    )


def test_config_secret_fields_repr_safe() -> None:
    """New modules/classes are discovered automatically, with no model list."""
    _assert_config_secret_fields_repr_safe()


def test_repr_guard_raises_for_plain_str_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """The #1856 falsifier: a plain-str field aliased to a secret name is flagged."""
    injected = create_model(
        "InjectedUser", __base__=actor_types.User, __module__=actor_types.__name__,
        payload=(str, Field("sentinel-secret", alias="client_secret")),
    )
    monkeypatch.setattr(actor_types, "InjectedUser", injected, raising=False)
    with pytest.raises(AssertionError, match=r"InjectedUser\.payload"):
        _assert_config_secret_fields_repr_safe()


def test_repr_guard_accepts_secretstr_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SecretStr field with the same secret alias is repr-safe and passes."""
    injected = create_model(
        "InjectedUser", __base__=actor_types.User, __module__=actor_types.__name__,
        payload=(SecretStr, Field(SecretStr("sentinel-secret"), alias="client_secret",
                                  json_schema_extra={"sensitive": True})),
    )
    monkeypatch.setattr(actor_types, "InjectedUser", injected, raising=False)
    _assert_config_secret_fields_repr_safe()


def test_repr_guard_accepts_repr_false_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plain-str secret field is repr-safe when it opts out of repr."""
    injected = create_model(
        "InjectedUser", __base__=actor_types.User, __module__=actor_types.__name__,
        payload=(str, Field("sentinel-secret", alias="client_secret", repr=False,
                             json_schema_extra={"sensitive": True})),
    )
    monkeypatch.setattr(actor_types, "InjectedUser", injected, raising=False)
    _assert_config_secret_fields_repr_safe()


@pytest.mark.parametrize("name", SECRET_NAMES)
def test_field_marker_guard_raises_for_unmarked_secret(
    monkeypatch: pytest.MonkeyPatch, name: str,
) -> None:
    injected = create_model(
        "InjectedUser", __base__=actor_types.User, __module__=actor_types.__name__,
        **{name: (str, "sentinel-secret")},
    )
    monkeypatch.setattr(actor_types, "InjectedUser", injected, raising=False)
    with pytest.raises(AssertionError, match=re.escape(f"InjectedUser.{name}")):
        _assert_config_secret_fields_marked()


@pytest.mark.parametrize("name", PUBLIC_NAMES)
def test_field_marker_guard_accepts_public_fields(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    injected = create_model(
        "InjectedUser", __base__=actor_types.User, __module__=actor_types.__name__,
        **{name: (str, "public-value")},
    )
    monkeypatch.setattr(actor_types, "InjectedUser", injected, raising=False)
    _assert_config_secret_fields_marked()
