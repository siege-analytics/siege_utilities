"""Validation for identifiers interpolated into structured CRM queries."""

import re

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DOTTED_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
# Provider record ids are opaque but must be safe to interpolate into a REST
# path segment: Salesforce 15/18-char alphanumeric ids, Zoho numeric ids and
# Dynamics GUIDs (hex with hyphens) all match. No path/query/OData-navigation
# delimiter (``/ ? # ( ) & ; .`` or whitespace) is allowed.
_RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# A value breaks out of ONE REST path segment if it contains a slash,
# backslash, query/fragment marker, or whitespace. Used for providers whose
# ids are more varied than the strict record-id form (e.g. HubSpot public ids
# such as ``Z7q!9xA``), where only breakout/navigation must be blocked.
_PATH_SEGMENT_UNSAFE = re.compile(r"[/\\?#\s]")


def _validate_identifier(identifier: str, *, allow_dotted: bool = False) -> str:
    """Return a safe ASCII identifier or raise ValueError.

    Each component starts with a letter or underscore, followed by letters,
    digits or underscores (including custom suffixes such as __c and __r).
    Relationship fields may opt into dot-separated components. Expressions,
    whitespace and query clauses are never accepted as identifiers.
    """
    pattern = _DOTTED_IDENTIFIER if allow_dotted else _IDENTIFIER
    if not isinstance(identifier, str) or pattern.fullmatch(identifier) is None:
        raise ValueError(f"Invalid CRM identifier: {identifier!r}")
    return identifier


def _validate_record_id(record_id: str) -> str:
    """Return a record id safe to interpolate into a REST path, or raise.

    Unlike :func:`_validate_identifier`, a record id may start with a digit and
    contain hyphens (GUIDs), but any path, query or OData-navigation delimiter
    breaks it out of its path segment and is rejected before the path is built.
    """
    if not isinstance(record_id, str) or _RECORD_ID.fullmatch(record_id) is None:
        raise ValueError(f"Invalid CRM record id: {record_id!r}")
    return record_id


def _validate_path_segment(value: str) -> str:
    """Return a value safe to interpolate into ONE REST path segment, or raise.

    Looser than :func:`_validate_record_id`: it permits provider id characters
    such as ``!`` (HubSpot public ids like ``Z7q!9xA``) but rejects anything
    that would break out of the segment or navigate the path — a slash,
    backslash, query/fragment marker, whitespace, a control character, an empty
    value, or a ``.`` / ``..`` navigation segment.
    """
    if (
        not isinstance(value, str)
        or value in ("", ".", "..")
        or _PATH_SEGMENT_UNSAFE.search(value) is not None
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
    ):
        raise ValueError(f"Invalid CRM path segment: {value!r}")
    return value
