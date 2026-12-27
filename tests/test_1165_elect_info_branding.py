"""#1165 — elect.info (Civic pine) PDF branding profile.

Acceptance:
- get_client_branding("elect_info") is non-empty Civic pine (paper/ink/pine/water),
  built on the #2144 token SoT (not a hardcode), never Siege navy/orange copy.
- The three civic faces (Source Serif 4 / Libre Franklin / Source Code Pro) are
  REGISTERED — no silent Helvetica fallback for elect_info.
- A fixture report renders to PDF containing "elect.info" + the caller's collar,
  and none of the Siege / Masai / Hillcrest header copy.
- save_tabular cannot emit PDF (a PDF is a composed document, not a DataFrame dump).
"""
from __future__ import annotations

import pytest

ELECT_INFO = "elect_info"
CIVIC = {"paper": "#ECEEE8", "ink": "#1A1C19", "pine": "#3C5A3A", "water": "#2F6B7A"}
FORBIDDEN_STRINGS = (
    "Siege Analytics Report", "Prepared by: Siege Analytics", "siegeanalytics.com",
    "Masai", "Hillcrest",
)
CIVIC_FACES = ("Source Serif 4", "Libre Franklin", "Source Code Pro")


# --- branding profile (token-derived, Civic pine) ---

def test_get_client_branding_elect_info_is_civic_pine():
    from siege_utilities.reporting.client_branding import ClientBrandingManager
    b = ClientBrandingManager().get_client_branding(ELECT_INFO)
    assert b, "elect_info branding is empty"
    assert b["name"] == "elect.info"
    colors = b["colors"]
    assert colors["primary"].upper() == CIVIC["pine"]
    assert colors["text_color"].upper() == CIVIC["ink"]
    assert colors["background"].upper() == CIVIC["paper"]
    assert colors["accent"].upper() == CIVIC["water"]
    # fonts are the civic faces, not Helvetica
    assert b["fonts"]["default_font"] == "Libre Franklin"
    assert b["fonts"]["display_font"] == "Source Serif 4"


def test_elect_info_is_token_backed_not_hardcoded():
    # Must come from the #2144 theming token SoT (tokens/elect_info.theme.json).
    from siege_utilities.reporting.theming import list_themes, get_theme
    assert ELECT_INFO in list_themes()
    assert get_theme(ELECT_INFO).to_branding_config()["name"] == "elect.info"


def test_elect_info_carries_the_civic_collar():
    # #1165: header left is the elect.info wordmark (never "Siege Analytics
    # Report"); the footer names elect.info + the reporting engine. The token
    # SoT owns colours/fonts; this collar layers over it.
    from siege_utilities.reporting.client_branding import ClientBrandingManager
    b = ClientBrandingManager().get_client_branding(ELECT_INFO)
    assert b["header"]["left_text"] == "elect.info"
    assert "Siege Analytics" not in b["header"].get("right_text", "")
    assert b["footer"]["left_text"] == "elect.info"
    # colours/fonts still came from the token, not the collar entry
    assert b["colors"]["primary"].upper() == CIVIC["pine"]


def test_elect_info_branding_has_no_siege_copy():
    from siege_utilities.reporting.client_branding import ClientBrandingManager
    import json
    blob = json.dumps(ClientBrandingManager().get_client_branding(ELECT_INFO))
    for s in ("Siege Analytics", "siegeanalytics.com", "#1D365D", "#FF6B35"):
        assert s not in blob, f"elect_info branding leaked Siege token/copy: {s!r}"


# --- fonts registered (no silent Helvetica) ---

def test_bundled_font_dir_resolves_from_installed_package():
    from siege_utilities.reporting.templates import base_template as bt
    d = bt._bundled_font_dir()
    assert d is not None and d.is_dir(), "vendored font dir not resolvable (packaging gap)"
    for face in CIVIC_FACES:
        # each family ships Regular + Bold static TTFs
        base = face.replace(" ", "")
        if face == "Source Serif 4":
            base = "SourceSerif4"
        assert (d / f"{base}-Regular.ttf").is_file()
        assert (d / f"{base}-Bold.ttf").is_file()


def test_civic_faces_are_registered_no_helvetica_fallback():
    pytest.importorskip("reportlab")
    from siege_utilities.reporting.templates import base_template as bt
    from reportlab.pdfbase import pdfmetrics
    registered = bt._register_bundled_fonts()
    assert set(CIVIC_FACES) <= registered, (
        f"civic faces not registered (would fall back to Helvetica): "
        f"missing {set(CIVIC_FACES) - registered}"
    )
    for face in CIVIC_FACES:
        pdfmetrics.getFont(face)          # Regular resolves
        pdfmetrics.getFont(f"{face}-Bold")  # Bold resolves (headings)


# --- fixture PDF renders Civic pine, no Siege copy ---

def test_fixture_pdf_renders_elect_info_with_collar_and_no_siege_copy(tmp_path):
    pytest.importorskip("reportlab")
    pypdf = pytest.importorskip("pypdf")
    from siege_utilities.reporting.report_generator import ReportGenerator

    rg = ReportGenerator(client_name=ELECT_INFO)
    collar = "As of: 2026-01-01 | Vintage: 2020 | Grain: county | Spec: ei-demo-1"
    content = rg.create_comprehensive_report(title="elect.info briefing")
    rg.add_text_section(content, title="Summary", text_content=f"{collar}\n\nOne paragraph of findings.")
    rg.add_table_section(content, title="Results",
                         table_data=[["County", "Value"], ["Travis", "120"]],
                         headers=["County", "Value"])
    out = tmp_path / "briefing.pdf"
    rg.generate_pdf_report(content, str(out))
    assert out.is_file() and out.stat().st_size > 0

    text = "".join(page.extract_text() or "" for page in pypdf.PdfReader(str(out)).pages)
    assert "elect.info" in text
    assert "As of: 2026-01-01" in text          # caller's collar survived
    for s in FORBIDDEN_STRINGS:
        assert s not in text, f"elect_info PDF leaked forbidden copy: {s!r}"


# --- save_tabular is not a PDF path ---

def test_save_tabular_cannot_emit_pdf():
    from siege_utilities.files.formats import TabularFormat
    assert "pdf" not in {f.value.lower() for f in TabularFormat}
    with pytest.raises(ValueError):
        TabularFormat("pdf")
