#!/usr/bin/env python3
"""Regenerate the bundled NAICS concordance CSVs from the Census XLSX files.

The U.S. Census Bureau publishes full NAICS concordances (public domain). This
script parses them into diffable CSVs that ``siege_utilities.reference.
naics_soc_crosswalk`` loads at runtime with the stdlib ``csv`` module (no
openpyxl dependency at runtime). Splits are preserved — a source code that maps
to several target codes produces several rows.

Sources (retrieved 2026-12-18):
  2017 -> 2022: https://www.census.gov/naics/concordances/2017_to_2022_NAICS.xlsx
  2012 -> 2017: https://www.census.gov/naics/concordances/2012_to_2017_NAICS.xlsx

Regenerate (openpyxl is a dev-time dependency only):
  python scripts/regen_naics_concordance.py \
      --xlsx-2017-2022 /path/2017_to_2022_NAICS.xlsx \
      --xlsx-2012-2017 /path/2012_to_2017_NAICS.xlsx

Or let it download the published files:
  python scripts/regen_naics_concordance.py --download
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path

SOURCES = {
    "naics_2017_to_2022.csv": (
        2017, 2022,
        "https://www.census.gov/naics/concordances/2017_to_2022_NAICS.xlsx",
    ),
    "naics_2012_to_2017.csv": (
        2012, 2017,
        "https://www.census.gov/naics/concordances/2012_to_2017_NAICS.xlsx",
    ),
}
OUT_DIR = Path(__file__).resolve().parents[1] / "siege_utilities" / "reference" / "data"
RETRIEVED = "2026-12-18"


def _parse_xlsx(path_or_bytes) -> list[tuple[str, str]]:
    """Return ordered (from_code, to_code) pairs from a concordance workbook.

    Row layout (verified against the published files): a 3-row header
    (title / note / column headings), then data rows whose column 0 is the
    source NAICS code and column 2 the target NAICS code.
    """
    import openpyxl

    wb = openpyxl.load_workbook(path_or_bytes, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    pairs: list[tuple[str, str]] = []
    for row in ws.iter_rows(min_row=4, values_only=True):
        frm, to = row[0], row[2]
        if frm is None or to is None:
            continue
        pairs.append((str(frm).strip(), str(to).strip()))
    return pairs


def _validate(pairs: list[tuple[str, str]]) -> None:
    """Fail loudly on a malformed parse (a data file must confirm, not BE, the answer)."""
    if not pairs:
        raise SystemExit("no concordance rows parsed — refusing to write an empty CSV")
    for frm, to in pairs:
        for code in (frm, to):
            if not (code.isdigit() and len(code) == 6):
                raise SystemExit(f"non-6-digit NAICS code parsed: {code!r} (row {frm}->{to})")


def _write_csv(out_path: Path, pairs: list[tuple[str, str]], from_year, to_year, url) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    buf.write(f"# NAICS {from_year} -> {to_year} full concordance (U.S. Census, public domain)\n")
    buf.write(f"# source: {url}\n")
    buf.write(f"# retrieved: {RETRIEVED}\n")
    buf.write("# regenerate: python scripts/regen_naics_concordance.py --download\n")
    buf.write("# One row per (from_code, to_code); a source split to N targets is N rows.\n")
    w = csv.writer(buf)
    w.writerow(["from_code", "to_code"])
    w.writerows(pairs)
    out_path.write_text(buf.getvalue(), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xlsx-2017-2022")
    ap.add_argument("--xlsx-2012-2017")
    ap.add_argument("--download", action="store_true", help="download the published XLSX files")
    args = ap.parse_args(argv)

    local = {
        "naics_2017_to_2022.csv": args.xlsx_2017_2022,
        "naics_2012_to_2017.csv": args.xlsx_2012_2017,
    }
    for name, (fy, ty, url) in SOURCES.items():
        src = local.get(name)
        if src:
            source = src
        elif args.download:
            import requests
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            source = io.BytesIO(resp.content)
        else:
            raise SystemExit(f"provide --xlsx-* paths or --download (missing source for {name})")
        pairs = _parse_xlsx(source)
        _validate(pairs)
        _write_csv(OUT_DIR / name, pairs, fy, ty, url)
        print(f"wrote {OUT_DIR / name}: {len(pairs)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
