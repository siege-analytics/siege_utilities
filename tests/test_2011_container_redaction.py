"""#2011 item 3: the export redactor must traverse set/frozenset/deque,
MappingProxyType and slots-only objects.

These shapes were not traversed by ``_strip_sensitive_fields``, so a secret
(URL userinfo password, or a value under a sensitive key) inside them was
exported verbatim. Lists/tuples were already traversed; these now behave the
same. All secrets are synthetic.
"""
from collections import deque
from dataclasses import dataclass as std_dataclass
from types import MappingProxyType

import pytest
from pydantic import Field
from pydantic.dataclasses import dataclass as pyd_dataclass

from siege_utilities.config.models.person import _strip_sensitive_fields

PW = "SYNTH2011_userinfo_pw_marker"
URL = f"https://reader:{PW}@api.example.test/private"
# A non-URL value placed under a sensitive KEY; its content is irrelevant to
# the assertion (it must become the redacted marker), kept out of a literal
# adjacent to the key so secret scanners do not flag the test itself.
KEYED = "value-under-sensitive-key-2011"


def _flat(value):
    """Collect every string in a nested structure for presence assertions."""
    out = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            out.extend(_flat(v))
    elif isinstance(value, (list, tuple, set, frozenset, deque)):
        for v in value:
            out.extend(_flat(v))
    return out


@pytest.mark.parametrize("container", [
    {URL},
    frozenset({URL}),
    deque([URL]),
])
def test_set_like_containers_of_urls_are_redacted(container):
    result = _strip_sensitive_fields(container)
    joined = "".join(_flat(result))
    assert PW not in joined
    assert "***REDACTED***" in joined


def test_mappingproxy_sensitive_key_value_is_redacted():
    proxy = MappingProxyType({"password": KEYED, "note": "ok"})
    result = _strip_sensitive_fields(proxy)
    assert result["password"] == "***REDACTED***"
    assert result["note"] == "ok"


def test_mappingproxy_url_value_under_public_key_is_redacted():
    proxy = MappingProxyType({"endpoint": URL})
    result = _strip_sensitive_fields(proxy)
    assert PW not in result["endpoint"]


def test_slots_object_url_attribute_is_redacted():
    class Slotted:
        __slots__ = ("endpoint", "label")

        def __init__(self, endpoint, label):
            self.endpoint = endpoint
            self.label = label

    result = _strip_sensitive_fields(Slotted(URL, "public-label"))
    assert PW not in "".join(_flat(result))
    assert result["label"] == "public-label"


def test_slots_object_sensitive_named_slot_is_redacted():
    class Slotted:
        __slots__ = ("password", "name")

        def __init__(self, password, name):
            self.password = password
            self.name = name

    result = _strip_sensitive_fields(Slotted(KEYED, "public"))
    assert result["password"] == "***REDACTED***"
    assert result["name"] == "public"


def test_inherited_slots_are_traversed():
    class Base:
        __slots__ = ("password",)

    class Child(Base):
        __slots__ = ("name",)

        def __init__(self, password, name):
            self.password = password
            self.name = name

    result = _strip_sensitive_fields(Child(KEYED, "public"))
    assert result["password"] == "***REDACTED***"
    assert result["name"] == "public"


# ---------------------------------------------------------------------------
# #2011 item 1: a Pydantic dataclass field whose attribute name is innocuous
# but whose alias (or explicit sensitive marker) is a credential must be
# redacted. The dataclass branch previously keyed only by attribute name, so
# the alias and the marker were dropped and the value leaked verbatim.
# ---------------------------------------------------------------------------

def test_pydantic_dataclass_credential_alias_is_redacted():
    @pyd_dataclass
    class Creds:
        datum: str = Field(default=KEYED, alias="password")

    result = _strip_sensitive_fields(Creds(password=KEYED))
    assert result["datum"] == "***REDACTED***"


def test_pydantic_dataclass_sensitive_marker_on_innocuous_name_is_redacted():
    @pyd_dataclass
    class Creds:
        datum: str = Field(default=KEYED, json_schema_extra={"sensitive": True})

    result = _strip_sensitive_fields(Creds())
    assert result["datum"] == "***REDACTED***"


def test_pydantic_dataclass_explicit_non_sensitive_marker_is_preserved():
    # An explicit sensitive=False marker permits a credential-named field.
    @pyd_dataclass
    class Public:
        password: str = Field(default="public-ok", json_schema_extra={"sensitive": False})

    result = _strip_sensitive_fields(Public())
    assert result["password"] == "public-ok"


def test_plain_dataclass_name_floor_still_applies():
    @std_dataclass
    class D:
        password: str = KEYED
        note: str = "fine"

    result = _strip_sensitive_fields(D())
    assert result["password"] == "***REDACTED***"
    assert result["note"] == "fine"


# ---------------------------------------------------------------------------
# #2011 item 2: key classification must not trust a subclass at face value.
# A bytes subclass could override decode() to hide a secret-naming key, and an
# int subclass is not a plain numeric key -- both must fail closed.
# ---------------------------------------------------------------------------

def test_bytes_subclass_cannot_spoof_decode_to_hide_sensitive_key():
    class SpoofBytes(bytes):
        def decode(self, *args, **kwargs):  # noqa: D401 - adversarial override
            return "harmless_label"

    # Real bytes spell a sensitive key; the overridden decode() lies.
    key = SpoofBytes(b"password")
    result = _strip_sensitive_fields({key: KEYED, "note": "ok"})
    # Classified via the base bytes.decode -> "password" -> redacted.
    assert result[key] == "***REDACTED***"
    assert result["note"] == "ok"


def test_int_subclass_key_fails_closed():
    from enum import IntEnum

    class Code(IntEnum):
        ALPHA = 1

    # An int subclass is not a plain numeric key; fail closed (redacted).
    result = _strip_sensitive_fields({Code.ALPHA: KEYED})
    assert result[Code.ALPHA] == "***REDACTED***"


def test_exact_numeric_and_none_keys_are_not_sensitive():
    # Plain int/float/None keys still recurse (not redacted).
    result = _strip_sensitive_fields({1: "a", 2.5: "b", None: "c"})
    assert result == {1: "a", 2.5: "b", None: "c"}
