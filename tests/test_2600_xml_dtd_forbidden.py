"""#2600 — remote XML is parsed with a DTD-forbidding, dependency-free guard.

``xml.etree.ElementTree`` expands internal entities, so parsing remote /
caller-influenced XML with it is a billion-laughs / quadratic-blowup DoS.
``siege_utilities.core._xml_safety.parse_xml_no_dtd`` forbids the DOCTYPE
(zero dependency), which fully prevents the expansion attacks, and
``scripts/check_unsafe_deserialization.py`` enforces that no bare ``xml.etree``
parse sink reappears on those boundaries.
"""
from __future__ import annotations

import ast
import importlib.util
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from siege_utilities.core._xml_safety import XMLSecurityError, parse_xml_no_dtd

_REPO = Path(__file__).resolve().parents[1]
_GATE = _REPO / "scripts" / "check_unsafe_deserialization.py"

_BILLION = (
    '<?xml version="1.0"?>\n'
    '<!DOCTYPE lolz [\n'
    '  <!ENTITY a "aaaaaaaaaa">\n'
    '  <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">\n'
    '  <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">\n'
    ']>\n'
    '<root>&c;</root>'
)
_EXTERNAL_DTD = (
    '<?xml version="1.0"?>\n<!DOCTYPE r SYSTEM "http://evil.example/x.dtd">\n<r/>'
)
_CLEAN_NS = '<r xmlns:x="http://ex/"><x:si><x:t>hi</x:t></x:si></r>'
_MALFORMED = "<r><unclosed></r>"


class TestParseXmlNoDtd:
    def test_billion_laughs_is_rejected_not_expanded(self):
        # Tamper (a): a DTD-based expansion payload must RAISE, not expand.
        start = time.monotonic()
        with pytest.raises(XMLSecurityError):
            parse_xml_no_dtd(_BILLION)
        # Raised at the DOCTYPE declaration start, so no expansion/hang.
        assert time.monotonic() - start < 1.0

    def test_external_dtd_is_rejected(self):
        with pytest.raises(XMLSecurityError):
            parse_xml_no_dtd(_EXTERNAL_DTD)

    def test_bytes_input_with_dtd_is_rejected(self):
        with pytest.raises(XMLSecurityError):
            parse_xml_no_dtd(_BILLION.encode("utf-8"))

    def test_clean_document_parses(self):
        # Tamper (b): a legitimate no-DTD document still parses fine.
        root = parse_xml_no_dtd("<root><a>hi</a><b>2</b></root>")
        assert root.tag == "root"
        assert [c.tag for c in root] == ["a", "b"]
        assert root[0].text == "hi"

    def test_namespaces_preserved_identically_to_elementtree(self):
        got = parse_xml_no_dtd(_CLEAN_NS)
        expected = ET.fromstring(_CLEAN_NS)
        assert [e.tag for e in got.iter()] == [e.tag for e in expected.iter()]
        assert got[0][0].tag == "{http://ex/}t"

    def test_malformed_raises_canonical_parse_error(self):
        # Must surface ElementTree.ParseError (not expat.ExpatError) so existing
        # call-site `except ET.ParseError` handlers keep working.
        with pytest.raises(ET.ParseError):
            parse_xml_no_dtd(_MALFORMED)

    def test_security_error_is_value_error(self):
        assert issubclass(XMLSecurityError, ValueError)


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_unsafe_deserialization", _GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gate = _load_gate()


def _findings(src: str):
    v = _gate._Visitor("probe.py")
    v.visit(ast.parse(src))
    return [f.expr for f in v.findings]


class TestDeserGateFlagsBareEtree:
    """Tamper (c): the gate goes RED if a site reverts to bare xml.etree."""

    def test_flags_aliased_fromstring(self):
        src = "import xml.etree.ElementTree as ET\nET.fromstring(data)\n"
        assert "xml.etree.ElementTree.fromstring()" in _findings(src)

    def test_flags_dotted_parse(self):
        src = "import xml.etree.ElementTree\nxml.etree.ElementTree.parse(fp)\n"
        assert "xml.etree.ElementTree.parse()" in _findings(src)

    def test_flags_bare_imported_fromstring(self):
        src = "from xml.etree.ElementTree import fromstring\nfromstring(data)\n"
        assert "xml.etree.ElementTree.fromstring()" in _findings(src)

    def test_flags_from_xml_etree_import_elementtree_alias(self):
        src = "from xml.etree import ElementTree as E\nE.XML(data)\n"
        assert "xml.etree.ElementTree.XML()" in _findings(src)

    def test_does_not_flag_the_safe_wrapper(self):
        src = (
            "from siege_utilities.core._xml_safety import parse_xml_no_dtd\n"
            "parse_xml_no_dtd(data)\n"
        )
        assert _findings(src) == []

    def test_does_not_flag_serialization_or_attribute_access(self):
        src = (
            "import xml.etree.ElementTree as ET\n"
            "ET.tostring(root)\n"
            "try:\n    pass\nexcept ET.ParseError:\n    pass\n"
        )
        assert _findings(src) == []

    def test_gate_main_fails_on_bare_etree_site(self, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "m.py").write_text(
            "import xml.etree.ElementTree as ET\n\n\ndef f(x):\n    return ET.fromstring(x)\n"
        )
        assert _gate.main([str(pkg)]) == 1

    def test_gate_main_passes_when_site_uses_wrapper(self, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "m.py").write_text(
            "from siege_utilities.core._xml_safety import parse_xml_no_dtd\n\n\n"
            "def f(x):\n    return parse_xml_no_dtd(x)\n"
        )
        assert _gate.main([str(pkg)]) == 0
