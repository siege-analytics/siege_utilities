"""
Census catalog populator — fetches metadata from Census API discovery endpoints.

Populates CensusCatalog instances from:
- ``/data/{year}/{dataset}/variables.json`` — variable definitions
- ``/data/{year}/{dataset}/groups.json`` — concept groupings
- ``/data/timeseries/{program}/{dataset}/variables.json`` — raw timeseries variables
- ``/data/timeseries/{program}/{dataset}/groups.json`` — raw timeseries groups

Passing ``year=None`` (the default) selects the yearless timeseries grammar.
Timeseries metadata is retained without timeseries-native table/subject/family
modeling; ACS-style grouping does not apply to its flat variable namespace.

Separated from ``catalog.py`` to keep the data model I/O-free.
"""

from __future__ import annotations

import logging
import re

import requests

from siege_utilities.config import CENSUS_API_BASE_URL
from .catalog import (
    CensusCatalog,
    CensusCatalogDataset,
    CensusSubject,
    CensusTable,
    CensusVariable,
    parse_variable_code,
)

__all__ = [
    'CensusCatalogPopulator',
]

log = logging.getLogger(__name__)

_DATASET_PATHS = {
    "acs5": "acs/acs5",
    "acs1": "acs/acs1",
    "dec/pl": "dec/pl",
    "dec/dhc": "dec/dhc",
    "dec/dp": "dec/dp",
    "dec/sf1": "dec/sf1",
}

_TIMESERIES_PATHS = {
    "eits/resconst": "timeseries/eits/resconst",
}


class CensusCatalogPopulator:
    """Populate a :class:`CensusCatalog` from the Census API discovery endpoints.

    Fetches ``variables.json`` and ``groups.json`` for a dataset (year-based
    ``/data/{year}/{dataset}/…`` or yearless
    ``/data/timeseries/{program}/{dataset}/…`` when ``year`` is ``None``) and
    builds the catalog's tables, subjects, variables and families. The
    *base_url* is normalized to an API root with a single terminal ``/data``
    component; a full dataset path is rejected rather than silently doubled.

    Args:
        base_url: Census API base URL (defaults to the configured
            ``CENSUS_API_BASE_URL``).
        timeout: Per-request timeout in seconds.
    """

    def __init__(
        self,
        base_url: str = CENSUS_API_BASE_URL,
        timeout: int = 30,
    ):
        # Discovery endpoints live under ``/data/{year}/{dataset}/...`` or
        # ``/data/timeseries/{program}/{dataset}/...`` when year is None;
        # ``_fetch_variables`` / ``_fetch_groups`` append that suffix
        # themselves. Normalize the base_url STRUCTURALLY so the final URL
        # has one terminal ``/data`` component and never doubles the dataset path,
        # for: host root ("https://api.census.gov"), trailing slash, "/data",
        # "/data/", and proxy prefixes ("https://proxy/census" -> ".../census/data").
        # A full dataset path ("https://api.census.gov/data/2023/acs/acs5")
        # already carries year+dataset and cannot be used as a base -- reject it
        # explicitly rather than silently producing "/data/2023/.../data/2023/...".
        self.base_url = self._normalize_base_url(base_url)
        self.timeout = timeout

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        """Return an API-root base_url with one terminal ``/data`` component.

        Validate the normalized candidate with Requests' URL preparation, then
        percent-decode that prepared path once to interpret ``%2f`` separators.
        ``%252f`` remains a literal ``%2f``, never a separator. Retain the original
        path checks so preparation cannot erase a previously rejected component
        (for example, by resolving dot segments). Outbound URLs still decode only
        ASCII unreserved characters and deduplicate terminal roots; preparation
        is validation-only and never replaces the returned URL.

        Raises:
            ValueError: If base_url on api.census.gov includes a full dataset path,
                such as ``/data/2023/acs/acs5`` or
                ``/data/timeseries/govs/schfin``; the fetchers append
                ``/{year}/{dataset}/...`` or ``/timeseries/{program}/{dataset}/...``
                themselves, so such a base_url would double the path.
                Other hosts accept arbitrary proxy prefixes,
                including ``/data/2023/gw`` and dataset-shaped paths.
        """
        from urllib.parse import unquote, urlsplit, urlunsplit

        parts = urlsplit(base_url)
        # Apply the host guard to equivalent spellings before HTTP normalization.
        hostname = unquote(parts.hostname or "").rstrip(".").lower()
        unreserved = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"

        def _decode_unreserved(match: re.Match[str]) -> str:
            char = chr(int(match.group()[1:], 16))
            return char if char in unreserved else match.group()

        # Preserve the existing outbound spelling, including reserved escapes.
        path = re.sub(r"%[0-9A-Fa-f]{2}", _decode_unreserved, parts.path)
        segments = [s for s in path.split("/") if s]

        # Collapse repeated terminal API-root components after removing empty
        # slash components; preserve 'data' inside legitimate proxy prefixes.
        new_segments = segments.copy()
        while new_segments and new_segments[-1] == "data":
            new_segments.pop()
        new_segments.append("data")
        new_path = "/" + "/".join(new_segments)
        normalized_url = urlunsplit((parts.scheme, parts.netloc, new_path, "", ""))

        # On the Census host, anything after /data other than repeated root
        # components is a dataset path, including yearless timeseries paths.
        # Proxy hosts own their path namespaces, regardless of their spelling.
        # Retain the original segment guard so preparation cannot erase a
        # rejected component (e.g. /data/%2e%2e or /data/%2fdata). Decode reserved
        # separators only in the prepared path, after Requests handles dot
        # segments and malformed escapes.
        validation_paths = [segments]
        if hostname == "api.census.gov":
            # Prepare the actual outbound candidate, not the raw input: our
            # unreserved decoding can join split escapes (%6%34 -> %64).
            # Requests then handles valid/invalid escapes exactly as at fetch
            # time. Interpret reserved escapes once, without recursive decoding
            # or reparsing decoded text as a URL. No HTTP is performed here.
            prepared = requests.models.PreparedRequest()
            prepared.prepare_url(normalized_url, None)
            validation_paths.append([s for s in unquote(prepared.path_url).split("/") if s])
        for validation_segments in validation_paths:
            for i, seg in enumerate(validation_segments):
                if (
                    hostname == "api.census.gov"
                    and seg == "data"
                    and i + 1 < len(validation_segments)
                    and validation_segments[i + 1] != "data"
                ):
                    raise ValueError(
                        f"base_url {base_url!r} includes a full dataset path "
                        f"(e.g. '/data/2023/acs/acs5' or "
                        f"'/data/timeseries/govs/schfin'). Pass the API root ending at "
                        f"'/data' or without it -- for example "
                        f"'https://api.census.gov' or 'https://api.census.gov/data'. "
                        f"_fetch_variables/_fetch_groups append "
                        f"'/{{year}}/{{dataset}}/...' or "
                        f"'/timeseries/{{program}}/{{dataset}}/...' themselves."
                    )

        return normalized_url

    def populate(
        self,
        dataset: str,
        year: int | None = None,
        survey_type: str = "",
    ) -> CensusCatalog:
        """Fetch discovery metadata and populate a catalog.

        Args:
            dataset: A year-based alias such as ``acs5``, or a timeseries path
                such as ``eits/resconst`` or ``timeseries/eits/resconst``.
            year: An integer selects ``{base_url}/{year}/{dataset_path}/``.
                ``None`` (the default) selects
                ``{base_url}/timeseries/{program}/{dataset}/``; an existing
                ``timeseries/`` prefix is preserved without duplication.
                Both grammars fetch ``variables.json`` and ``groups.json``.
            survey_type: Dataset survey label; defaults to the input dataset.

        Returns:
            A catalog containing a dataset whose ID is the input ``dataset``
            for timeseries, or ``{dataset}_{year}`` for year-based discovery.
            Timeseries retain raw metadata in ``timeseries_variables`` and
            ``timeseries_groups`` because ACS-style table/family grouping does
            not apply. Both fields remain ``None`` for year-based datasets.

        Raises:
            requests.HTTPError: If either discovery endpoint returns an HTTP
                error; no partial catalog is returned.
        """
        if year is None:
            dataset_path = _TIMESERIES_PATHS.get(dataset, dataset)
            if not dataset_path.startswith("timeseries/"):
                dataset_path = f"timeseries/{dataset_path}"
        else:
            dataset_path = _DATASET_PATHS.get(dataset, dataset)
        raw_variables = self._fetch_variables(dataset_path, year)
        raw_groups = self._fetch_groups(dataset_path, year)

        tables = self._build_tables(raw_variables)

        # A year-based dataset that returns variables but yields no tables means
        # neither the authoritative `group` field nor the variable-code grammar
        # recognised any of this dataset's variables — fail loudly instead of
        # returning a silently-empty catalog that logs success.
        if year is not None and raw_variables and not tables:
            raise ValueError(
                f"{dataset}/{year}: fetched {len(raw_variables)} variables but "
                f"recognised no tables — none carried a usable `group` id and no "
                f"code matched the known grammars. The variable metadata may be "
                f"an unexpected shape for this dataset."
            )

        # Populate each table's dataset-level geography availability from the
        # dataset's geography.json (#2241). A sub-fetch failure degrades to []
        # (WARN) rather than hard-failing the whole catalog build; a malformed
        # response raises (inside _fetch_geography_levels).
        if year is not None and tables:
            geography_levels = self._fetch_geography_levels(dataset_path, year)
            for table in tables:
                table.geography_levels = list(geography_levels)

        subjects = self._build_subjects(raw_groups, tables)

        catalog = CensusCatalog()
        catalog.add_tables(tables)
        catalog.build_families()

        for subject in subjects:
            catalog.add_subject(subject)

        ds = CensusCatalogDataset(
            dataset_id=dataset if year is None else f"{dataset}_{year}",
            survey_type=survey_type or dataset,
            year=year,
            subjects=subjects,
            tables={t.table_id: t for t in tables},
        )
        if year is None:
            ds.timeseries_variables = raw_variables
            ds.timeseries_groups = raw_groups
        catalog.add_dataset(ds)

        if year is None:
            log.info(
                "Populated catalog for %s: ACS-style table/family grouping does "
                "not apply to timeseries; retrieved %d raw variables",
                dataset,
                len(raw_variables),
            )
        else:
            log.info(
                "Populated catalog for %s/%d: %d tables, %d families, %d subjects",
                dataset,
                year,
                len(catalog.tables),
                len(catalog.families),
                len(catalog.subjects),
            )
        return catalog

    def _fetch_variables(self, dataset_path: str, year: int | None) -> dict:
        """Fetch variables; ``year=None`` expects a ``timeseries/...`` path."""
        if year is None:
            url = f"{self.base_url}/{dataset_path}/variables.json"
        else:
            url = f"{self.base_url}/{year}/{dataset_path}/variables.json"
        log.debug("Fetching variables from %s", url)
        resp = requests.get(url, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        return data.get("variables", {})

    def _fetch_groups(self, dataset_path: str, year: int | None) -> list[dict]:
        """Fetch groups; ``year=None`` expects a ``timeseries/...`` path."""
        if year is None:
            url = f"{self.base_url}/{dataset_path}/groups.json"
        else:
            url = f"{self.base_url}/{year}/{dataset_path}/groups.json"
        log.debug("Fetching groups from %s", url)
        resp = requests.get(url, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        return data.get("groups", [])

    def _fetch_geography_levels(self, dataset_path: str, year: int) -> list[str]:
        """Return the dataset's published geography-level NAMES from geography.json.

        e.g. ``["us", "region", "state", "county", "tract", ...]``. These are
        DATASET-level availability (what levels the dataset publishes), not
        per-table — the Census API does not expose per-table geography, so every
        table in a dataset gets the same list.

        Defensive (the aperture guard): a missing endpoint is a loud warn + ``[]``
        (never silent); a present-but-unexpected shape RAISES rather than
        emitting empty geography_levels, so a future/changed dataset shape is
        detected, not dropped.
        """
        url = f"{self.base_url}/{year}/{dataset_path}/geography.json"
        log.debug("Fetching geography from %s", url)
        try:
            resp = requests.get(url, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            log.warning(
                "No geography.json for %s/%s (%s); geography_levels left empty.",
                dataset_path, year, exc,
            )
            return []
        data = resp.json()
        fips = data.get("fips")
        if not fips or not isinstance(fips, list) or not all(
            isinstance(g, dict) and g.get("name") for g in fips
        ):
            raise ValueError(
                f"Unexpected geography.json shape for {dataset_path}/{year}: "
                f"expected a non-empty top-level 'fips' list of {{'name': ...}} "
                f"objects, got keys {list(data.keys())}."
            )
        return [g["name"] for g in fips]

    # A Census variable's ``group`` is the authoritative table id. It resolves
    # grammars parse_variable_code deliberately does not: 2020 decennial
    # ``P1_001N`` -> ``P1`` and 2010-SF ``P001001`` -> ``P1`` (NOT ``P001``),
    # while ACS ``B01001_001E`` -> ``B01001`` matches the parsed id. Metadata-
    # only variables (NAME, GEO_ID) carry no usable group (empty / ``N/A``).
    _TABLE_GROUP_RE = re.compile(r"^[A-Z]{1,3}\d{1,5}[A-Z]{0,2}$")

    def _build_tables(self, raw_variables: dict) -> list[CensusTable]:
        table_vars: dict[str, list[CensusVariable]] = {}
        table_meta: dict[str, dict] = {}

        for code, meta in raw_variables.items():
            group = (meta.get("group") or "").strip()
            parsed = parse_variable_code(code)

            # Prefer the authoritative group id; fall back to the parsed code
            # (ACS grammars) only when there is no usable group (#1544 item 1b).
            if self._TABLE_GROUP_RE.match(group):
                table_id = group
                stat_type = (
                    parsed["stat_type"] if parsed
                    else ("M" if code.endswith("M") else "E")
                )
            elif parsed is not None:
                table_id = parsed["table_id"]
                stat_type = parsed["stat_type"]
            else:
                continue

            label = meta.get("label", "")
            concept = meta.get("concept", "")

            var = CensusVariable(
                code=code,
                label=label,
                concept=concept,
                table_id=table_id,
                stat_type=stat_type,
            )

            table_vars.setdefault(table_id, []).append(var)
            if table_id not in table_meta:
                table_meta[table_id] = {
                    "concept": concept,
                    "group": meta.get("group", ""),
                }

        tables = []
        for table_id, variables in sorted(table_vars.items()):
            meta = table_meta.get(table_id, {})
            estimate_vars = [v for v in variables if v.stat_type == "E"]
            tables.append(
                CensusTable(
                    table_id=table_id,
                    label=meta.get("concept", ""),
                    concept=meta.get("concept", ""),
                    variables=sorted(estimate_vars, key=lambda v: v.code),
                )
            )

        return tables

    def _build_subjects(
        self,
        raw_groups: list[dict],
        tables: list[CensusTable],
    ) -> list[CensusSubject]:
        table_lookup = {t.table_id: t for t in tables}

        group_to_tables: dict[str, list[CensusTable]] = {}
        for group_info in raw_groups:
            group_name = group_info.get("name", "")
            if not group_name or group_name == "N/A":
                continue

            table = table_lookup.get(group_name)
            if table is None:
                continue

            description = group_info.get("description", "")
            concept_key = _subject_key(description)
            group_to_tables.setdefault(concept_key, []).append(table)

        subjects = []
        for concept_key, group_tables in sorted(group_to_tables.items()):
            if not concept_key:
                continue
            subjects.append(
                CensusSubject(
                    subject_id=concept_key.lower().replace(" ", "_"),
                    label=concept_key,
                    tables=sorted(group_tables, key=lambda t: t.table_id),
                )
            )

        return subjects


def _subject_key(description: str) -> str:
    if not description:
        return ""
    parts = description.upper().split("--")
    if len(parts) >= 2:
        return parts[0].strip().title()
    return description.strip().title()
