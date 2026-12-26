"""Dependency-free XML parsing hardened against entity-expansion DoS (#2600).

The standard library ``xml.etree.ElementTree`` is documented as *not secure
against maliciously constructed data*: it is vulnerable to the "billion laughs"
and quadratic-blowup internal-entity-expansion attacks (it does NOT resolve
external entities, so XXE file disclosure is not a concern — only expansion
DoS). Those attacks all require a ``<!DOCTYPE ...>`` declaration with an
internal subset that defines entities.

:func:`parse_xml_no_dtd` forbids the DOCTYPE outright, which fully prevents the
expansion attacks **with zero third-party dependency** (keeping siege's
stdlib-only stance — e.g. ``geo/providers/omb_delineation.py`` deliberately
avoids adding a dep). A standalone ``expat`` guard raises at the DOCTYPE
declaration *start* — before any entity is defined or expanded — so a hostile
payload is rejected in O(prolog) time with no memory blow-up. A document with
no DTD is then parsed by the normal ``ElementTree`` path, so namespaces and all
other parsing semantics are preserved exactly.

Use this at every boundary that parses XML from a remote or otherwise
caller-influenced source. ``scripts/check_unsafe_deserialization.py`` enforces
that bare ``xml.etree`` parsing does not reappear on those boundaries.
"""
from __future__ import annotations

import xml.etree.ElementTree as _ET
import xml.parsers.expat as _expat
from typing import Union

__all__ = ["XMLSecurityError", "parse_xml_no_dtd"]


class XMLSecurityError(ValueError):
    """Raised when an XML document declares a DTD/DOCTYPE.

    A DTD is the prerequisite for billion-laughs / quadratic entity-expansion
    DoS, so it is rejected before any parsing work is done. Subclasses
    ``ValueError`` so existing ``except ValueError`` handlers at call sites keep
    working.
    """


def _reject_doctype(*_args: object) -> None:
    raise XMLSecurityError(
        "XML DTD/DOCTYPE declaration is not allowed "
        "(entity-expansion DoS guard, #2600)"
    )


class _PrologParsed(Exception):
    """Internal sentinel: the prolog ended (root element reached) with no DTD."""


def parse_xml_no_dtd(text: Union[str, bytes]) -> _ET.Element:
    """Parse *text* into an :class:`xml.etree.ElementTree.Element`, rejecting any DTD.

    Args:
        text: XML document as ``str`` or ``bytes``.

    Returns:
        The parsed root element (identical to ``ElementTree.fromstring`` for a
        DTD-free document, namespaces and all).

    Raises:
        XMLSecurityError: The document declares a ``<!DOCTYPE>`` / DTD.
        xml.etree.ElementTree.ParseError: The document is not well-formed
            (same error type the stdlib parser raises, so existing handlers are
            unaffected).
    """
    # Guard pass: a standalone expat parser raises at the DOCTYPE declaration
    # start (before the internal subset is read / any entity is expanded), and
    # stops as soon as the root element opens (a DTD can only appear in the
    # prolog, so there is nothing left to check past that point — the guard is
    # O(prolog), not O(document)).
    guard = _expat.ParserCreate()
    guard.StartDoctypeDeclHandler = _reject_doctype

    def _stop_at_root(*_args: object) -> None:
        raise _PrologParsed

    guard.StartElementHandler = _stop_at_root
    try:
        guard.Parse(text, True)
    except _PrologParsed:
        pass  # reached the root element with no DTD → safe
    except _expat.ExpatError:
        # Malformed input: do not surface expat's error type. Fall through so
        # ElementTree raises its canonical ParseError, which existing call-site
        # ``except ET.ParseError`` handlers already expect.
        pass
    return _ET.fromstring(text)
