"""
Census table catalog — hierarchical metadata for Census tables and variables.

Hierarchy: Dataset → Subject → Family → Table → Variable

The key abstraction is **Family**, which the Census Bureau does not expose
natively. Two family types exist:

- **Race iteration families**: tables like B19001 / B19001A–I share a root
  table; the letter suffix signals the race/ethnicity iteration.
- **Topical kinship families**: tables like B19001, B19013, B19025 share a
  subject-area prefix and related concepts (all income-related).

Both family types are first-class objects in the catalog.
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

log = logging.getLogger(__name__)

# Table ID pattern: prefix letter(s) + 5-digit number + optional letter suffix
# Examples: B19001, B19001A, C17001, CP05
_TABLE_ID_RE = re.compile(
    r"^(?P<prefix>[A-Z]{1,3})"
    r"(?P<number>\d{5})"
    r"(?P<suffix>[A-Z])?$"
)

# Variable-code grammars (#1544 item 1). The ACS-era code shapes:
#   - detailed / race / Puerto-Rico iterations: B19001_001E, B19001A_001E,
#     C17001_001E, B05001PR_001E (1-3 alpha, 5 digits, 0-2 letter suffix)
#   - data profiles: DP02_0001E, DP1_0001C (DP + 1-2 digits)
#   - subject tables: S0101_001E, S0101_C01_001E (S + 4 digits, optional _Cnn)
# followed by "_" + a 3-4 digit cell number + an optional stat-type suffix.
#
# Decennial (P1_001N, H1_001N) and underscore-less 2010 SF codes (P001001) are
# deliberately NOT handled here — their table-id derivation needs a grammar-
# aware splitter and touches parse_table_id / family detection; tracked as 1b.
_VARIABLE_CODE_RE = re.compile(
    r"^(?P<table>[A-Z]{1,3}\d{5}[A-Z]{0,2}|DP\d{1,2}|S\d{4}(?:_C\d{2})?)"
    r"_(?P<seq>\d{3,4})"
    # Valid stat-type suffixes only: estimate/MOE (E/M, annotation flag EA/MA),
    # profile count/percent (C/PE/PM/PC). A bogus suffix like `X` is rejected.
    r"(?P<stat_type>PE|PM|PC|EA|MA|E|M|C)?$"
)


def parse_variable_code(code: str) -> Optional[dict]:
    """Parse a Census variable code into ``{table_id, seq, stat_type}``.

    Accepts ACS detailed and race/PR iterations, data-profile (DP) and subject
    (S) tables. Returns ``None`` for anything else (including decennial/SF
    codes, tracked separately as #1544 item 1b). ``stat_type`` is ``"M"`` for a
    margin-of-error cell and ``"E"`` otherwise.
    """
    m = _VARIABLE_CODE_RE.match(code)
    if m:
        stat = m.group("stat_type")
        return {
            "table_id": m.group("table"),
            "seq": m.group("seq"),
            "stat_type": "M" if stat in ("M", "MA", "PM") else "E",
        }
    return None

__all__ = ["CensusCatalog", "CensusCatalogDataset", "CensusFamily", "CensusSubject", "CensusTable", "CensusVariable", "FamilyType", "SearchLevel", "SearchResult", "detect_race_iteration_families", "detect_topical_families", "parse_table_id", "parse_variable_code"]


class SearchLevel(Enum):
    DATASET = "dataset"
    SUBJECT = "subject"
    FAMILY = "family"
    TABLE = "table"
    VARIABLE = "variable"


@dataclass
class SearchResult:
    level: SearchLevel
    id: str
    label: str
    score: float
    obj: object = field(repr=False)


class FamilyType(Enum):
    RACE_ITERATION = "race_iteration"
    TOPICAL_KINSHIP = "topical_kinship"


@dataclass
class CensusVariable:
    code: str
    label: str
    concept: str
    table_id: str
    stat_type: str = "E"

    @classmethod
    def parse_code(cls, code: str) -> Optional[dict]:
        return parse_variable_code(code)


@dataclass
class CensusTable:
    table_id: str
    label: str
    concept: str
    universe: str = ""
    variables: list[CensusVariable] = field(default_factory=list)
    # DATASET-level geography availability (the levels this dataset publishes,
    # from its geography.json), NOT per-table: `geo_level in t.geography_levels`
    # means "the dataset offers this level", not "THIS table is queryable there"
    # (the Census API does not expose per-table geography and errors at query
    # time if a specific table isn't available at a geography). Populated by
    # CensusCatalogPopulator; an empty list ALWAYS means the geography.json
    # sub-fetch failed/was unavailable (logged at WARN), never "no levels".
    geography_levels: list[str] = field(default_factory=list)

    @property
    def parsed_id(self) -> Optional[dict]:
        return parse_table_id(self.table_id)

    @property
    def root_table_id(self) -> Optional[str]:
        parsed = self.parsed_id
        if parsed is None:
            return None
        return f"{parsed['prefix']}{parsed['number']}"

    @property
    def race_suffix(self) -> Optional[str]:
        parsed = self.parsed_id
        if parsed is None:
            return None
        return parsed.get("suffix")


@dataclass
class CensusFamily:
    family_id: str
    family_type: FamilyType
    root_table_id: str
    tables: list[CensusTable] = field(default_factory=list)
    description: str = ""

    @property
    def table_ids(self) -> list[str]:
        return [t.table_id for t in self.tables]


@dataclass
class CensusSubject:
    subject_id: str
    label: str
    families: list[CensusFamily] = field(default_factory=list)
    tables: list[CensusTable] = field(default_factory=list)

    @property
    def all_tables(self) -> list[CensusTable]:
        family_tables = [t for f in self.families for t in f.tables]
        return family_tables + self.tables


@dataclass
class CensusCatalogDataset:
    """Dataset metadata; ``year=None`` identifies a yearless timeseries.

    Timeseries discovery retains raw variable and group metadata in
    ``timeseries_variables`` and ``timeseries_groups``. These fields are
    ``None`` for year-based datasets; timeseries-native grouping is not modeled.
    """

    dataset_id: str
    survey_type: str
    year: int | None = None
    subjects: list[CensusSubject] = field(default_factory=list)
    tables: dict[str, CensusTable] = field(default_factory=dict)
    timeseries_variables: dict | None = None
    timeseries_groups: list[dict] | None = None


def parse_table_id(table_id: str) -> Optional[dict]:
    """Split a Census table ID into its ``prefix``, ``number`` and ``suffix``.

    Accepts IDs of the form ``<1-3 letters><5 digits>[<1 letter>]`` (e.g.
    ``B19001``, ``B19001A``, ``C17001``).

    Args:
        table_id: The table ID to parse.

    Returns:
        A dict with keys ``prefix``, ``number`` and ``suffix`` (``suffix`` is
        ``None`` for an un-iterated base table), or ``None`` when *table_id*
        does not match the Census table-ID grammar.
    """
    m = _TABLE_ID_RE.match(table_id)
    if not m:
        return None
    return {
        "prefix": m.group("prefix"),
        "number": m.group("number"),
        "suffix": m.group("suffix"),
    }


def detect_race_iteration_families(
    tables: list[CensusTable],
) -> list[CensusFamily]:
    """Group race/ethnicity iteration tables into :class:`CensusFamily` objects.

    A race iteration family shares a root table (e.g. ``B19001`` with its
    ``B19001A``–``B19001I`` iterations); the trailing letter suffix signals the
    race/ethnicity iteration. Only suffixed tables seed a family; the
    un-suffixed base table, when present, is included as the first member.

    Args:
        tables: Candidate tables to group.

    Returns:
        One :class:`CensusFamily` of type ``RACE_ITERATION`` per detected root
        table, sorted by root table ID.
    """
    roots: dict[str, list[CensusTable]] = {}
    for table in tables:
        parsed = parse_table_id(table.table_id)
        if parsed is None:
            continue
        if parsed["suffix"] is None:
            continue
        root = f"{parsed['prefix']}{parsed['number']}"
        roots.setdefault(root, []).append(table)

    families = []
    for root_id, suffixed_tables in sorted(roots.items()):
        base_table = _find_table_by_id(tables, root_id)
        all_members = ([base_table] if base_table else []) + sorted(
            suffixed_tables, key=lambda t: t.table_id
        )
        families.append(
            CensusFamily(
                family_id=f"race:{root_id}",
                family_type=FamilyType.RACE_ITERATION,
                root_table_id=root_id,
                tables=all_members,
                description=f"Race/ethnicity iterations of {root_id}",
            )
        )

    return families


def detect_topical_families(
    tables: list[CensusTable],
    max_number_gap: int = 100,
) -> list[CensusFamily]:
    """Group topically related base tables into :class:`CensusFamily` objects.

    A topical kinship family gathers un-suffixed base tables that share a
    subject-area prefix and sit within *max_number_gap* of each other in table
    number (e.g. income tables ``B19001``, ``B19013``, ``B19025``), further
    subdivided by concept. Groups with fewer than two members are dropped.

    Args:
        tables: Candidate base tables to cluster (suffixed iterations are
            ignored).
        max_number_gap: Maximum gap in table number for two tables to be
            treated as numerically adjacent within one family.

    Returns:
        One :class:`CensusFamily` of type ``TOPICAL_KINSHIP`` per detected
        group.
    """
    base_tables: dict[str, list[CensusTable]] = {}
    for table in tables:
        parsed = parse_table_id(table.table_id)
        if parsed is None or parsed["suffix"] is not None:
            continue
        prefix = parsed["prefix"]
        base_tables.setdefault(prefix, []).append(table)

    families = []
    for prefix, prefix_tables in sorted(base_tables.items()):
        sorted_tables = sorted(
            prefix_tables, key=lambda t: int(parse_table_id(t.table_id)["number"])
        )

        groups = _cluster_by_numeric_proximity(sorted_tables, max_number_gap)

        for group in groups:
            if len(group) < 2:
                continue

            concept_groups = _subgroup_by_concept(group)

            for concept_key, members in concept_groups.items():
                if len(members) < 2:
                    continue

                root = members[0]
                families.append(
                    CensusFamily(
                        family_id=f"topic:{root.table_id}",
                        family_type=FamilyType.TOPICAL_KINSHIP,
                        root_table_id=root.table_id,
                        tables=members,
                        description=(
                            f"Topically related tables near {root.table_id}"
                        ),
                    )
                )

    return families


def _cluster_by_numeric_proximity(
    sorted_tables: list[CensusTable],
    max_gap: int,
) -> list[list[CensusTable]]:
    if not sorted_tables:
        return []
    clusters: list[list[CensusTable]] = [[sorted_tables[0]]]
    for table in sorted_tables[1:]:
        prev = clusters[-1][-1]
        prev_num = int(parse_table_id(prev.table_id)["number"])
        curr_num = int(parse_table_id(table.table_id)["number"])
        if curr_num - prev_num <= max_gap:
            clusters[-1].append(table)
        else:
            clusters.append([table])
    return clusters


def _subgroup_by_concept(
    tables: list[CensusTable],
    min_keyword_overlap: int = 1,
) -> dict[str, list[CensusTable]]:
    if not tables:
        return {}

    keywords_per_table = [
        (table, _concept_keywords(table.concept)) for table in tables
    ]

    # Greedy clustering: each table joins the first cluster it shares
    # enough keywords with, or starts a new cluster.
    clusters: list[list[CensusTable]] = []
    cluster_keywords: list[set[str]] = []

    for table, kws in keywords_per_table:
        placed = False
        for i, ckws in enumerate(cluster_keywords):
            if len(kws & ckws) >= min_keyword_overlap:
                clusters[i].append(table)
                cluster_keywords[i] |= kws
                placed = True
                break
        if not placed:
            clusters.append([table])
            cluster_keywords.append(set(kws))

    return {
        clusters[i][0].table_id: clusters[i] for i in range(len(clusters))
    }


_CONCEPT_STOP_WORDS = frozenset({
    "IN", "THE", "OF", "FOR", "BY", "AND", "OR", "TO", "A", "AN",
    "WITH", "PAST", "LAST", "MONTHS", "YEARS", "YEAR", "12",
})


def _concept_keywords(concept: str) -> set[str]:
    if not concept:
        return set()
    words = concept.upper().split()
    # Strip parenthesized race qualifiers
    cleaned = []
    depth = 0
    for w in words:
        if "(" in w:
            depth += 1
        if depth == 0:
            cleaned.append(w)
        if ")" in w:
            depth = max(0, depth - 1)
    return {w for w in cleaned if w not in _CONCEPT_STOP_WORDS}


def _find_table_by_id(
    tables: list[CensusTable], table_id: str
) -> Optional[CensusTable]:
    for table in tables:
        if table.table_id == table_id:
            return table
    return None


def _tokenize_query(query: str) -> list[str]:
    return [w for w in query.upper().split() if w not in _CONCEPT_STOP_WORDS]


def _text_score(text: str, tokens: list[str]) -> float:
    upper = text.upper()
    words = set(upper.split())
    score = 0.0
    for token in tokens:
        if token in words:
            score += 1.0
        elif token in upper:
            score += 0.5
    return score


def _id_score(obj_id: str, tokens: list[str]) -> float:
    upper = obj_id.upper()
    for token in tokens:
        if token == upper:
            return 2.0
        if token in upper:
            return 1.0
    return 0.0


def _score_table(table: CensusTable, tokens: list[str]) -> float:
    score = _id_score(table.table_id, tokens)
    score += _text_score(table.concept, tokens)
    score += _text_score(table.label, tokens) * 0.5
    return score


def _score_family(family: CensusFamily, tokens: list[str]) -> float:
    score = _text_score(family.description, tokens)
    score += _id_score(family.root_table_id, tokens)
    for table in family.tables:
        ts = _text_score(table.concept, tokens)
        if ts > 0:
            score += ts * 0.3
            break
    return score


def _score_subject(subject: CensusSubject, tokens: list[str]) -> float:
    return _text_score(subject.label, tokens) + _id_score(subject.subject_id, tokens)


def _score_variable(var: CensusVariable, tokens: list[str]) -> float:
    score = _id_score(var.code, tokens)
    score += _text_score(var.label, tokens) * 0.8
    score += _text_score(var.concept, tokens) * 0.3
    return score


def _score_dataset(ds: CensusCatalogDataset, tokens: list[str]) -> float:
    score = _id_score(ds.dataset_id, tokens)
    score += _text_score(ds.survey_type, tokens)
    for token in tokens:
        if token == str(ds.year):
            score += 1.0
    return score


class CensusCatalog:
    """In-memory catalog of Census datasets, subjects, families, tables and variables.

    Holds the hierarchical Census metadata model (Dataset → Subject → Family →
    Table → Variable) in simple dict indexes. Build one with the ``add_*``
    registration methods (or :class:`CensusCatalogPopulator`), then retrieve
    members by ID with the ``get_*`` lookups or enumerate them via the
    ``tables`` / ``families`` / ``subjects`` / ``datasets`` properties (each
    returns a copy). Pure data model — no network or disk I/O.
    """

    def __init__(self) -> None:
        self._datasets: dict[str, CensusCatalogDataset] = {}
        self._tables: dict[str, CensusTable] = {}
        self._families: dict[str, CensusFamily] = {}
        self._subjects: dict[str, CensusSubject] = {}

    # -- Registration --

    def add_table(self, table: CensusTable) -> None:
        self._tables[table.table_id] = table

    def add_tables(self, tables: list[CensusTable]) -> None:
        for table in tables:
            self.add_table(table)

    def add_family(self, family: CensusFamily) -> None:
        self._families[family.family_id] = family

    def add_subject(self, subject: CensusSubject) -> None:
        self._subjects[subject.subject_id] = subject

    def add_dataset(self, dataset: CensusCatalogDataset) -> None:
        self._datasets[dataset.dataset_id] = dataset

    # -- Lookup --

    def get_table(self, table_id: str) -> Optional[CensusTable]:
        return self._tables.get(table_id)

    def get_family(self, family_id: str) -> Optional[CensusFamily]:
        return self._families.get(family_id)

    def get_subject(self, subject_id: str) -> Optional[CensusSubject]:
        return self._subjects.get(subject_id)

    def get_dataset(self, dataset_id: str) -> Optional[CensusCatalogDataset]:
        return self._datasets.get(dataset_id)

    # -- Queries --

    @property
    def tables(self) -> dict[str, CensusTable]:
        return dict(self._tables)

    @property
    def families(self) -> dict[str, CensusFamily]:
        return dict(self._families)

    @property
    def subjects(self) -> dict[str, CensusSubject]:
        return dict(self._subjects)

    @property
    def datasets(self) -> dict[str, CensusCatalogDataset]:
        return dict(self._datasets)

    def tables_for_geography(self, geo_level: str) -> list[CensusTable]:
        return [
            t
            for t in self._tables.values()
            if geo_level in t.geography_levels
        ]

    def geography_for_table(self, table_id: str) -> list[str]:
        """Return the geography levels supported by *table_id*.

        Raises:
            KeyError: If *table_id* is not in the catalog.
        """
        table = self._tables.get(table_id)
        if table is None:
            raise KeyError(
                f"Table {table_id!r} not found in catalog; "
                f"use search() to discover valid table IDs"
            )
        return list(table.geography_levels)

    def families_for_table(self, table_id: str) -> list[CensusFamily]:
        return [
            f
            for f in self._families.values()
            if table_id in f.table_ids
        ]

    # -- Search --

    def search(
        self,
        query: str,
        level: Optional[SearchLevel] = None,
        dataset: Optional[str] = None,
        max_results: int = 25,
    ) -> list[SearchResult]:
        """Search the catalog across multiple levels.

        Args:
            query: Free-text search query.
            level: Restrict to a single search level, or None for all.
            dataset: Filter TABLE and VARIABLE results to tables belonging
                to this dataset. Has no effect on FAMILY, SUBJECT, or
                DATASET level results (those are cross-dataset).
            max_results: Maximum results to return.
        """
        tokens = _tokenize_query(query)
        if not tokens:
            return []

        dataset_table_ids: Optional[set[str]] = None
        if dataset:
            ds = self._datasets.get(dataset)
            if ds is not None:
                dataset_table_ids = set(ds.tables.keys())

        results: list[SearchResult] = []

        if level is None or level == SearchLevel.TABLE:
            for table in self._tables.values():
                if dataset_table_ids is not None and table.table_id not in dataset_table_ids:
                    continue
                score = _score_table(table, tokens)
                if score > 0:
                    results.append(SearchResult(
                        level=SearchLevel.TABLE,
                        id=table.table_id,
                        label=table.label or table.concept,
                        score=score,
                        obj=table,
                    ))

        if level is None or level == SearchLevel.FAMILY:
            for family in self._families.values():
                score = _score_family(family, tokens)
                if score > 0:
                    results.append(SearchResult(
                        level=SearchLevel.FAMILY,
                        id=family.family_id,
                        label=family.description,
                        score=score,
                        obj=family,
                    ))

        if level is None or level == SearchLevel.SUBJECT:
            for subject in self._subjects.values():
                score = _score_subject(subject, tokens)
                if score > 0:
                    results.append(SearchResult(
                        level=SearchLevel.SUBJECT,
                        id=subject.subject_id,
                        label=subject.label,
                        score=score,
                        obj=subject,
                    ))

        if level is None or level == SearchLevel.VARIABLE:
            for table in self._tables.values():
                if dataset_table_ids is not None and table.table_id not in dataset_table_ids:
                    continue
                for var in table.variables:
                    score = _score_variable(var, tokens)
                    if score > 0:
                        results.append(SearchResult(
                            level=SearchLevel.VARIABLE,
                            id=var.code,
                            label=var.label,
                            score=score,
                            obj=var,
                        ))

        if level is None or level == SearchLevel.DATASET:
            for ds in self._datasets.values():
                score = _score_dataset(ds, tokens)
                if score > 0:
                    results.append(SearchResult(
                        level=SearchLevel.DATASET,
                        id=ds.dataset_id,
                        label=f"{ds.survey_type} {ds.year}",
                        score=score,
                        obj=ds,
                    ))

        results.sort(key=lambda r: (-r.score, r.id))
        return results[:max_results]

    # -- Bulk operations --

    def build_families(self, max_topical_gap: int = 100) -> None:
        all_tables = list(self._tables.values())

        race_families = detect_race_iteration_families(all_tables)
        for f in race_families:
            self._families[f.family_id] = f

        topical_families = detect_topical_families(
            all_tables, max_number_gap=max_topical_gap
        )
        for f in topical_families:
            self._families[f.family_id] = f

        log.info(
            "Built %d race iteration families and %d topical families from %d tables",
            len(race_families),
            len(topical_families),
            len(all_tables),
        )

    def __len__(self) -> int:
        return len(self._tables)

    def __repr__(self) -> str:
        return (
            f"CensusCatalog("
            f"tables={len(self._tables)}, "
            f"families={len(self._families)}, "
            f"subjects={len(self._subjects)}, "
            f"datasets={len(self._datasets)})"
        )
