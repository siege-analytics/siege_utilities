# Vendored OFL fonts — elect.info profile (#1165)

These are the packaged runtime subset for the `elect_info` PDF branding profile
(Civic pine). The design-master SoT is `gs://storeminder-design-assets`; these
in-repo static TTFs are the OFL upstream subset bundled so the PDF reporter
registers the civic faces instead of falling back to Helvetica. The SIL Open
Font License 1.1 permits bundling the fonts provided each family's license text
ships alongside — the `OFL-*.txt` files here satisfy that.

Static TTF instances only (ReportLab `TTFont` requires static, not variable).
Regular + Bold per family; registered via `base_template._register_fonts`.

| Family | Files | Role | Upstream source | Version | License |
|---|---|---|---|---|---|
| Source Serif 4 | SourceSerif4-{Regular,Bold}.ttf | display / titles / ledes | github.com/adobe-fonts/source-serif (release branch, TTF/) | 4.005 | OFL-1.1 (OFL-SourceSerif4.txt) |
| Libre Franklin | LibreFranklin-{Regular,Bold}.ttf | body / default | github.com/impallari/Libre-Franklin (master, fonts/TTF/) | 3.000 | OFL-1.1 (OFL-LibreFranklin.txt) |
| Source Code Pro | SourceCodePro-{Regular,Bold}.ttf | callout / mono (ids, figures, collar) | github.com/adobe-fonts/source-code-pro (release branch, TTF/) | 2.042 | OFL-1.1 (OFL-SourceCodePro.txt) |

Do NOT hotlink these from a worker at render time; they are vendored on purpose.
To refresh: re-fetch the static TTFs from the upstream OFL repos above, keep the
family name tables intact ("Source Serif 4" / "Libre Franklin" / "Source Code Pro"
— these must match the `elect_info.theme.json` typography tokens), re-commit with
the matching OFL text.
