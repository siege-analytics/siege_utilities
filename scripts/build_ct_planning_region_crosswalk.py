#!/usr/bin/env python3
"""Regenerate the vendored Connecticut 2020->2022 planning-region crosswalk.

Connecticut replaced its eight legacy counties (FIPS 09001-09015) with nine
councils-of-government *planning regions* adopted by the Census Bureau as
county-equivalents for the 2022+ vintage (FIPS 09110-09190). The county-
equivalent code embedded in every descendant GEOID (county, county
subdivision, tract, block group, block) therefore changes between the
2020/2021 and 2022+ vintages. Block, block-group and tract *geometry* did not
change (Federal Register 2020-27459 and 2022-12063): the planning regions were
Connecticut's 2020 PSAP participants, so the 2020 tabulation nests within them.

This script derives the authoritative crosswalk from real Census Bureau files
and writes small, checksummed CSV artifacts plus a PROVENANCE.md under
``siege_utilities/geo/crosswalk/data/ct_planning_region_2022/``. It is a
developer tool (it hits the network); the derived CSVs are committed and loaded
at runtime, so this script is never run in CI.

Authoritative inputs
--------------------
1. ``ct_cou_to_cousub_crosswalk.txt`` -- Census Bureau official county ->
   county-subdivision crosswalk for the planning-region change. Maps every
   whole town to (old county, new planning region), and therefore both the
   county-equivalent recode (09001-09015 <-> 09110-09190, many-to-many) and the
   county-subdivision recode (1:1, suffix preserved).
2. ``2020_Gaz_tracts_national.zip`` / ``2023_Gaz_tracts_national.zip`` -- Census
   Gazetteer tract files. The old (county-prefixed) and new (region-prefixed)
   tract listings. Land-tract suffixes are unique statewide and identical
   across the two vintages, giving an unambiguous 1:1 RENAMED tract map.
3. ``2020_Gaz_cousubs_national.zip`` -- Census Gazetteer county-subdivision file,
   for town land area (ALAND), used to compute the land-area allocation weight
   when a legacy county splits across several planning regions.

Design notes
------------
* Land tract / block group / block: 1:1 RENAMED. Only the 5-digit
  county-equivalent prefix changes; the suffix is preserved. Block groups and
  blocks are *not* vendored -- they nest in exactly one tract, so the runtime
  derives their new GEOID from the tract map (parent tract prefix swap).
* Legacy county <-> planning region: many-to-many. A county's area is
  distributed across the regions its towns belong to (and vice versa). The
  ``area_weight``/``area_reverse_weight`` columns are computed here from town
  land area. ``population_weight``/``housing_weight`` are intentionally left
  empty: the choice of the *default* apportionment weight for county-equivalent
  queries is a pending design decision (#1795) and must not be pre-empted here.
  All three are allocation *shares* and conserve to 1.0, so the mechanism and
  its conservation tests are weight-type agnostic.
* Zero-population water tracts (suffix 9900xx) are the only sub-county units
  whose suffix is not statewide-unique; their per-region assignment needs
  block-level water data not present in these files, so they are recorded as
  ``unsupported`` and the runtime preserves the raising guard for them.

Usage::

    python -I scripts/build_ct_planning_region_crosswalk.py            # download + build
    python -I scripts/build_ct_planning_region_crosswalk.py --source-dir /tmp/ct  # cache
    python -I scripts/build_ct_planning_region_crosswalk.py --offline --source-dir /tmp/ct
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import logging
import sys
import urllib.request
import zipfile
from pathlib import Path

log = logging.getLogger("build_ct_crosswalk")

# --- source files -----------------------------------------------------------

COUSUB_CROSSWALK_URL = (
    "https://www2.census.gov/geo/docs/reference/ct_change/"
    "ct_cou_to_cousub_crosswalk.txt"
)
GAZ_TRACTS_2020_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2020_Gazetteer/2020_Gaz_tracts_national.zip"
)
GAZ_TRACTS_2023_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2023_Gazetteer/2023_Gaz_tracts_national.zip"
)
GAZ_COUSUBS_2020_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2020_Gazetteer/2020_Gaz_cousubs_national.zip"
)
# 2020 Census Redistricting Data (P.L. 94-171) for Connecticut: town-level
# total population (P1) and total housing units (H1) for the population- and
# housing-unit allocation weights. Keyless bulk download.
PL94_CT_2020_URL = (
    "https://www2.census.gov/programs-surveys/decennial/2020/data/"
    "01-Redistricting_File--PL_94-171/Connecticut/ct2020.pl.zip"
)

SOURCES = {
    "ct_cou_to_cousub_crosswalk.txt": COUSUB_CROSSWALK_URL,
    "2020_Gaz_tracts_national.zip": GAZ_TRACTS_2020_URL,
    "2023_Gaz_tracts_national.zip": GAZ_TRACTS_2023_URL,
    "2020_Gaz_cousubs_national.zip": GAZ_COUSUBS_2020_URL,
    "ct2020.pl.zip": PL94_CT_2020_URL,
}

STATE_FIPS = "09"
# Connecticut tract suffixes for all-water tracts, whose per-region assignment
# is not resolvable from these files (see module docstring).
WATER_TRACT_SUFFIXES = frozenset({"990000", "990100"})

# Old legacy county codes and new planning-region codes, for validation only.
OLD_COUNTY_CODES = frozenset(
    {"09001", "09003", "09005", "09007", "09009", "09011", "09013", "09015"}
)
NEW_REGION_CODES = frozenset(
    {"09110", "09120", "09130", "09140", "09150", "09160", "09170", "09180",
     "09190"}
)


def _download(url: str, dest: Path) -> None:
    log.info("Downloading %s -> %s", url, dest.name)
    with urllib.request.urlopen(url, timeout=180) as resp:  # noqa: S310 (census.gov)
        data = resp.read()
    dest.write_bytes(data)
    log.info("  %s bytes", len(data))


def _ensure_sources(source_dir: Path, offline: bool) -> dict[str, str]:
    """Return {filename: sha256}; download missing files unless offline."""
    source_dir.mkdir(parents=True, exist_ok=True)
    checksums: dict[str, str] = {}
    for name, url in SOURCES.items():
        path = source_dir / name
        if not path.exists():
            if offline:
                raise FileNotFoundError(
                    f"Offline mode but source file is missing: {path}. "
                    f"Run without --offline to download it from {url}."
                )
            _download(url, path)
        checksums[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return checksums


def _read_gaz_tract_geoids(zip_path: Path) -> list[str]:
    """Connecticut tract GEOIDs from a Census Gazetteer tracts zip."""
    with zipfile.ZipFile(zip_path) as zf:
        member = next(n for n in zf.namelist() if n.lower().endswith(".txt"))
        text = zf.read(member).decode("latin-1")
    rows = text.splitlines()
    header = rows[0].split("\t")
    geoid_idx = next(i for i, h in enumerate(header) if h.strip().upper() == "GEOID")
    out = []
    for line in rows[1:]:
        fields = line.split("\t")
        geoid = fields[geoid_idx].strip()
        if geoid.startswith(STATE_FIPS):
            out.append(geoid)
    return out


def _read_cousub_land_area(zip_path: Path) -> dict[str, int]:
    """Map 10-digit CT county-subdivision GEOID -> land area (sq m)."""
    with zipfile.ZipFile(zip_path) as zf:
        member = next(n for n in zf.namelist() if n.lower().endswith(".txt"))
        text = zf.read(member).decode("latin-1")
    rows = text.splitlines()
    header = [h.strip() for h in rows[0].split("\t")]
    geoid_idx = header.index("GEOID")
    aland_idx = header.index("ALAND")
    areas: dict[str, int] = {}
    for line in rows[1:]:
        fields = line.split("\t")
        geoid = fields[geoid_idx].strip()
        if geoid.startswith(STATE_FIPS):
            areas[geoid] = int(fields[aland_idx].strip() or "0")
    return areas


def _read_cousub_pop_housing(zip_path: Path) -> dict[str, tuple[int, int]]:
    """Map 10-digit CT county-subdivision GEOID -> (total pop, total housing).

    Parses the 2020 P.L. 94-171 files (pipe-delimited): the geographic header
    (``ctgeo2020.pl``) at summary level 060 gives LOGRECNO -> cousub GEOID;
    segment 1 field index 5 is P1 total population (``P0010001``) and segment 2
    field index 149 is H1 total housing units (``H0010001``).
    """
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        geo_name = next(n for n in names if n.endswith("geo2020.pl"))
        seg1_name = next(n for n in names if n.endswith("000012020.pl"))
        seg2_name = next(n for n in names if n.endswith("000022020.pl"))
        geo = zf.read(geo_name).decode("latin-1").splitlines()
        seg1 = zf.read(seg1_name).decode("latin-1").splitlines()
        seg2 = zf.read(seg2_name).decode("latin-1").splitlines()

    # LOGRECNO -> cousub GEOID for summary level 060 (state-county-cousub).
    logrec_to_geoid: dict[str, str] = {}
    for line in geo:
        f = line.split("|")
        if f[2] == "060":
            geoid = f[9]
            if geoid[:2] == STATE_FIPS and not geoid.endswith("00000"):
                logrec_to_geoid[f[7]] = geoid

    def _by_logrec(lines: list[str], field_index: int) -> dict[str, int]:
        out: dict[str, int] = {}
        for line in lines:
            f = line.split("|")
            out[f[4]] = int(f[field_index])
        return out

    pop = _by_logrec(seg1, 5)    # P0010001 total population
    housing = _by_logrec(seg2, 149)  # H0010001 total housing units

    result: dict[str, tuple[int, int]] = {}
    for logrec, geoid in logrec_to_geoid.items():
        result[geoid] = (pop.get(logrec, 0), housing.get(logrec, 0))
    if not result:
        raise ValueError(f"No CT county-subdivision records parsed from {zip_path}")
    return result


def _read_cousub_crosswalk(txt_path: Path) -> list[dict[str, str]]:
    """Parse the Census county -> county-subdivision crosswalk (pipe-delimited).

    The header carries embedded newlines inside quoted field names, so the csv
    module (which honours quoting) is used rather than a naive line split.
    """
    text = txt_path.read_text(encoding="utf-8-sig")
    reader = csv.reader(io.StringIO(text), delimiter="|", quotechar='"')
    raw_header = next(reader)
    # Normalise header names (strip the "(INCITS..)" continuation lines).
    header = [h.split("\n")[0].strip() for h in raw_header]
    rows = []
    for fields in reader:
        # The file ends with a single-column GLOSSARY section; keep only
        # full-width data rows for the state, skipping blanks and the glossary.
        if len(fields) != len(header):
            continue
        if fields[0].strip() != STATE_FIPS:
            continue
        rows.append(dict(zip(header, (f.strip() for f in fields))))
    if not rows:
        raise ValueError(f"No Connecticut data rows parsed from {txt_path}")
    return rows


def _build(source_dir: Path) -> dict[str, list[dict]]:
    cousub_rows = _read_cousub_crosswalk(source_dir / "ct_cou_to_cousub_crosswalk.txt")
    town_area = _read_cousub_land_area(source_dir / "2020_Gaz_cousubs_national.zip")
    town_pop_housing = _read_cousub_pop_housing(source_dir / "ct2020.pl.zip")
    tracts_2020 = _read_gaz_tract_geoids(source_dir / "2020_Gaz_tracts_national.zip")
    tracts_2023 = _read_gaz_tract_geoids(source_dir / "2023_Gaz_tracts_national.zip")

    # --- county-subdivision (town): 1:1 RENAMED -----------------------------
    cousub_out: list[dict] = []
    # (old_county, new_region) -> list of (cousub_geoid_old) for real towns
    county_region_towns: dict[tuple[str, str], list[str]] = {}
    for r in cousub_rows:
        old_geoid = r["OLD_COUSUB_GEOID"]
        new_geoid = r["NEW_COUSUB_GEOID"]
        cousubfp = r["COUSUBFP"]
        old_county = STATE_FIPS + r["OLD_COUNTYFP"]
        new_region = STATE_FIPS + r["NEW_COUNTYFP"]
        if old_county not in OLD_COUNTY_CODES or new_region not in NEW_REGION_CODES:
            raise ValueError(
                f"Unexpected county/region code in crosswalk row: "
                f"{old_county}->{new_region}"
            )
        # "County subdivisions not defined" (COUSUBFP 00000) is a water/
        # unorganized placeholder, not a town: it is not a 1:1 cousub mapping
        # and carries no land area, so exclude it from both outputs.
        if cousubfp == "00000":
            continue
        cousub_out.append({
            "source_geoid": old_geoid,
            "target_geoid": new_geoid,
            "relationship": "RENAMED",
            "name": r.get("COUSUB_NAMELSAD", ""),
        })
        county_region_towns.setdefault((old_county, new_region), []).append(old_geoid)

    # --- legacy county <-> planning region: many-to-many --------------------
    # Three authoritative town-level measures for the allocation weight; which
    # one is the default is the pending #1795 ruling (see module docstring).
    def _measure(geoid: str, kind: str) -> int:
        if kind == "area":
            if geoid not in town_area:
                raise ValueError(f"Town absent from gazetteer land-area file: {geoid}")
            return town_area[geoid]
        if geoid not in town_pop_housing:
            raise ValueError(f"Town absent from PL94 pop/housing file: {geoid}")
        pop, housing = town_pop_housing[geoid]
        return pop if kind == "population" else housing

    def town_sum(geoids: list[str], kind: str) -> int:
        return sum(_measure(g, kind) for g in geoids)

    kinds = ("area", "population", "housing")
    county_total = {k: {} for k in kinds}
    region_total = {k: {} for k in kinds}
    for (county, region), towns in county_region_towns.items():
        for k in kinds:
            piece = town_sum(towns, k)
            county_total[k][county] = county_total[k].get(county, 0) + piece
            region_total[k][region] = region_total[k].get(region, 0) + piece

    # relationship: SPLIT if the source county fans out to >1 region; MERGED if
    # the target region draws from >1 county; RENAMED if strictly 1:1.
    county_fanout: dict[str, set[str]] = {}
    region_fanin: dict[str, set[str]] = {}
    for county, region in county_region_towns:
        county_fanout.setdefault(county, set()).add(region)
        region_fanin.setdefault(region, set()).add(county)

    def _share(piece: int, total: int) -> float:
        # A zero denominator (no measure in the county/region) cannot be
        # apportioned by this measure; leave it to the caller's weight choice.
        return round(piece / total, 10) if total else 0.0

    county_out: list[dict] = []
    for (county, region), towns in sorted(county_region_towns.items()):
        if len(county_fanout[county]) > 1:
            rel = "SPLIT"
        elif len(region_fanin[region]) > 1:
            rel = "MERGED"
        else:
            rel = "RENAMED"
        row = {"source_geoid": county, "target_geoid": region, "relationship": rel}
        column = {"area": "area", "population": "population", "housing": "housing"}
        for k in kinds:
            piece = town_sum(towns, k)
            row[f"{column[k]}_weight"] = _share(piece, county_total[k][county])
            row[f"{column[k]}_reverse_weight"] = _share(piece, region_total[k][region])
        county_out.append(row)

    # --- tract: 1:1 RENAMED for land; water recorded as unsupported ---------
    suffix_to_new: dict[str, list[str]] = {}
    for g in tracts_2023:
        suffix_to_new.setdefault(g[5:], []).append(g)
    tract_out: list[dict] = []
    unsupported_out: list[dict] = []
    for old in sorted(tracts_2020):
        suffix = old[5:]
        if suffix in WATER_TRACT_SUFFIXES:
            unsupported_out.append({
                "source_geoid": old,
                "reason": "all-water tract; per-region assignment needs "
                          "block-level water data absent from source files",
            })
            continue
        matches = suffix_to_new.get(suffix)
        if not matches or len(matches) != 1:
            raise ValueError(
                f"Land tract {old} suffix {suffix} did not map 1:1 in 2023 "
                f"(matches={matches}); water-tract handling may need revisiting."
            )
        tract_out.append({
            "source_geoid": old,
            "target_geoid": matches[0],
            "relationship": "RENAMED",
        })

    return {
        "county": county_out,
        "cousub": cousub_out,
        "tract": tract_out,
        "unsupported_tract": unsupported_out,
    }


def _write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    log.info("Wrote %s (%d rows)", path.name, len(rows))


def _write_outputs(out_dir: Path, built: dict, checksums: dict[str, str]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(
        out_dir / "county.csv", built["county"],
        ["source_geoid", "target_geoid", "relationship",
         "area_weight", "area_reverse_weight",
         "population_weight", "population_reverse_weight",
         "housing_weight", "housing_reverse_weight"],
    )
    _write_csv(
        out_dir / "cousub.csv", built["cousub"],
        ["source_geoid", "target_geoid", "relationship", "name"],
    )
    _write_csv(
        out_dir / "tract.csv", built["tract"],
        ["source_geoid", "target_geoid", "relationship"],
    )
    _write_csv(
        out_dir / "unsupported_tract.csv", built["unsupported_tract"],
        ["source_geoid", "reason"],
    )
    _write_provenance(out_dir, built, checksums)


def _write_provenance(out_dir: Path, built: dict, checksums: dict[str, str]) -> None:
    lines = [
        "# Connecticut 2020->2022 planning-region crosswalk -- provenance",
        "",
        "Generated by `scripts/build_ct_planning_region_crosswalk.py` from the",
        "authoritative U.S. Census Bureau files below. Do not hand-edit the CSVs;",
        "re-run the generator. See the script docstring for the full design.",
        "",
        "## Source files (SHA-256)",
        "",
    ]
    for name, url in SOURCES.items():
        lines.append(f"- `{name}`")
        lines.append(f"  - URL: {url}")
        lines.append(f"  - sha256: `{checksums[name]}`")
    lines += [
        "",
        "## Vintage semantics",
        "",
        "- Source vintage: 2020/2021 (legacy counties 09001-09015).",
        "- Target vintage: 2022+ (planning regions 09110-09190).",
        "- Block/block-group/tract geometry is unchanged across the recode",
        "  (Federal Register 2020-27459, 2022-12063); only the county-equivalent",
        "  prefix of a GEOID changes. Tract suffixes are preserved.",
        "",
        "## Geography coverage & row counts",
        "",
        f"- county.csv: {len(built['county'])} directed legacy-county <-> "
        "planning-region pairs (many-to-many).",
        f"- cousub.csv: {len(built['cousub'])} county-subdivision (town) 1:1 "
        "RENAMED pairs.",
        f"- tract.csv: {len(built['tract'])} land-tract 1:1 RENAMED pairs.",
        f"- unsupported_tract.csv: {len(built['unsupported_tract'])} all-water "
        "tracts recorded as unsupported (raising guard preserved).",
        "- Block group and block: not vendored; derived at runtime from the",
        "  tract map by nesting (parent-tract prefix swap).",
        "",
        "## Allocation weighting",
        "",
        "- Land units (tract/BG/block/cousub) are 1:1 (weight 1.0); weighting is",
        "  moot there. Weighting only applies to legacy-county <-> region",
        "  apportionment.",
        "- All three candidate weights are computed from authoritative 2020",
        "  town-level measures and are allocation shares that conserve to 1.0 per",
        "  source (forward) and per target (reverse): `area_*` from Gazetteer",
        "  land area, `population_*` from PL94 P1 (total population), `housing_*`",
        "  from PL94 H1 (total housing units).",
        "- Which one is the runtime DEFAULT for county-equivalent apportionment",
        "  is the pending #1795 ruling; the other land levels are 1:1 and",
        "  unaffected.",
        "",
        "## Reverse-mapping semantics",
        "",
        "- Forward = source (earlier vintage) -> target (later vintage).",
        "- `*_reverse_weight` is the target's share contributed by the source",
        "  (overlap / target size), for new-to-old lineage.",
        "",
    ]
    (out_dir / "PROVENANCE.md").write_text("\n".join(lines), encoding="utf-8")
    log.info("Wrote PROVENANCE.md")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    default_out = (
        Path(__file__).resolve().parent.parent
        / "siege_utilities" / "geo" / "crosswalk" / "data"
        / "ct_planning_region_2022"
    )
    parser.add_argument(
        "--source-dir", type=Path, default=Path("/tmp/ct_crosswalk_sources"),
        help="Directory to cache downloaded Census source files.",
    )
    parser.add_argument(
        "--out-dir", type=Path, default=default_out,
        help="Directory to write the vendored CSV artifacts.",
    )
    parser.add_argument(
        "--offline", action="store_true",
        help="Do not download; require all source files already present.",
    )
    args = parser.parse_args(argv)

    checksums = _ensure_sources(args.source_dir, args.offline)
    built = _build(args.source_dir)
    _write_outputs(args.out_dir, built, checksums)
    log.info("Done. Output in %s", args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
