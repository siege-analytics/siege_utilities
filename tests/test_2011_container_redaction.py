"""#2011 item 3: the export redactor must traverse set/frozenset/deque,
MappingProxyType and slots-only objects.

These shapes were not traversed by ``_strip_sensitive_fields``, so a secret
(URL userinfo password, or a value under a sensitive key) inside them was
exported verbatim. Lists/tuples were already traversed; these now behave the
same. All secrets are synthetic.
"""
from collections import deque
from types import MappingProxyType

import pytest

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
