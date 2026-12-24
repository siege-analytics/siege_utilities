"""
Crosswalk processor for transforming data between Census boundary years.

This module provides functions to apply crosswalk relationships to transform
data from one Census boundary vintage to another. It handles:

- One-to-one mappings: Simple GEOID rename
- One-to-many (splits): Disaggregate data using weights
- Many-to-one (merges): Aggregate data using weights

Example usage:
    from siege_utilities.geo.crosswalk import apply_crosswalk, WeightMethod

    # Transform 2010 data to 2020 boundaries
    df_2020 = apply_crosswalk(
        df=df_2010,
        source_year=2010,
        target_year=2020,
        weight_method=WeightMethod.AREA,
        aggregation_func='sum'
    )
"""

import logging
import re
from typing import Callable, Iterable, List, Optional, Union

import pandas as pd
import numpy as np

from .relationship_types import (
    RelationshipType,
    WeightMethod,
    GeographyChange,
    is_material_weight,
)
from .crosswalk_client import get_crosswalk
# The usable-MOE rule is shared with the temporal time-series builder (#1477).
from .._acs_moe import usable_moe as _usable_moe

__all__ = [
    'CrosswalkProcessor',
    'apply_crosswalk',
    'apply_crosswalk_chain',
    'get_merged_tracts',
    'get_split_tracts',
    'identify_boundary_changes',
    'normalize_to_year',
]

log = logging.getLogger(__name__)


# A Census ACS margin-of-error variable code: a table id (detailed, collapsed,
# subject, profile, supplemental or comparison profile table, with an
# optional race/iteration letter and an optional Puerto Rico ``PR`` suffix,
# so ``B05001PR`` and ``B06004APR`` match), optional middle segments such as
# a subject-table column (``_C01``) or a comparison-profile year (``_2020``),
# and a cell number, ending in ``M`` (or ``PM`` for a percent). Estimates end
# in ``E``/``PE``. Annotation columns (``...MA``/``...EA``) do not match.
_ACS_MOE_CODE = re.compile(r'[A-Z]+\d+[A-Z]?(?:PR)?(?:_C?\d+)*_\d+P?M')


def _rss_over_sources(
    frame: pd.DataFrame, contribution: str, target: str, source: str,
) -> pd.Series:
    """Combine ``w * MOE`` contributions into one MOE per target.

    Contributions of the same source to one target come from one estimate and
    are perfectly correlated, so they are summed linearly first. Distinct
    sources are then combined by root-sum-of-squares, the Census ACS
    handbook's formula for a sum of independent estimates. Missing
    contributions are skipped here; the caller applies the missing-contributor
    rule.
    """
    per_source = frame.groupby([target, source], dropna=False)[contribution].sum(min_count=1)
    return (per_source ** 2).groupby(level=0).sum(min_count=1) ** 0.5


def _acs_moe_columns(columns: Iterable) -> List[str]:
    """Return the ACS margin-of-error columns among *columns*, in order.

    Census API names identify a margin of error by its ``M`` suffix
    (``B01001_001M`` is the MOE of ``B01001_001E``), so a column is an MOE by
    its code even when its estimate is not in the frame.
    """
    return [c for c in columns if isinstance(c, str) and _ACS_MOE_CODE.fullmatch(c)]


def _step_allocation_weight(
    crosswalk_df: pd.DataFrame, weight_method: WeightMethod,
) -> pd.Series:
    """Per-row allocation weight for a crosswalk step, by ``weight_method``.

    This mirrors the weight :meth:`CrosswalkProcessor.transform` applies to an
    extensive value, so a chain MOE recomputed from these coefficients is
    consistent with the values the same chain produces. AREA/POPULATION/HOUSING
    read their weight column; EQUAL allocates ``1/N`` across a source's N
    targets.
    """
    if weight_method == WeightMethod.EQUAL:
        n_targets = crosswalk_df.groupby('source_geoid')['target_geoid'].transform('nunique')
        return 1.0 / n_targets
    column = {
        WeightMethod.AREA: 'area_weight',
        WeightMethod.POPULATION: 'population_weight',
        WeightMethod.HOUSING: 'housing_weight',
    }[weight_method]
    if column not in crosswalk_df.columns:
        raise ValueError(
            f"Crosswalk is missing the '{column}' column required for "
            f"{weight_method.value} weighting."
        )
    return pd.to_numeric(crosswalk_df[column], errors='coerce')


def _chain_lineage(
    source_df: pd.DataFrame,
    crosswalks: List[pd.DataFrame],
    geoid_column: str,
    weight_method: WeightMethod,
) -> pd.DataFrame:
    """Compose per-(original-row, final-GEOID) allocation coefficients.

    Each step multiplies the running coefficient by that step's allocation
    weight (:func:`_step_allocation_weight`); an unmatched GEOID maps to itself
    with weight 1.0, exactly as ``transform`` keeps unmatched sources. The
    result has one row per (original row index ``orig``, final ``geoid``) with
    the composed ``coef``. This is the DataFrame-driven generalization of
    ``LongitudinalAligner._recompute_chain_moes``'s lineage, so a source split
    by one step and rejoined by a later step is grouped back under one
    original row.
    """
    lineage = pd.DataFrame({
        'orig': range(len(source_df)),
        'geoid': source_df[geoid_column].to_numpy(),
        'coef': 1.0,
    })
    for crosswalk_df in crosswalks:
        step_w = _step_allocation_weight(crosswalk_df, weight_method)
        xwalk = crosswalk_df[['source_geoid', 'target_geoid']].assign(
            _alloc=step_w.to_numpy()
        )
        step = lineage.merge(
            xwalk, left_on='geoid', right_on='source_geoid', how='left',
        )
        unmatched = step['target_geoid'].isna()
        step.loc[unmatched, 'target_geoid'] = step.loc[unmatched, 'geoid']
        step.loc[unmatched, '_alloc'] = 1.0
        step['coef'] = step['coef'] * step['_alloc'].astype(float)
        lineage = (
            step.groupby(['orig', 'target_geoid'], as_index=False, dropna=False)['coef']
            .sum()
            .rename(columns={'target_geoid': 'geoid'})
        )
    return lineage


def _recompute_chain_moes_over_crosswalks(
    source_df: pd.DataFrame,
    result_df: pd.DataFrame,
    crosswalks: List[pd.DataFrame],
    geoid_column: str,
    weight_method: WeightMethod,
) -> pd.DataFrame:
    """Overwrite ACS MOE columns in *result_df* with chain-correct values.

    A single ``transform`` combines pieces of one source linearly and distinct
    sources by root-sum-of-squares, but across a multi-step chain a source
    split by one step and rejoined by a later step arrives as two apparently
    independent sources, which understates its MOE by ``1/sqrt(k)`` for ``k``
    equal pieces (#2128). This composes the whole chain's allocation weights
    into one coefficient per (original row, final target) and applies the rule
    once -- per original row linear, across original rows root-sum-of-squares
    -- the same math as ``LongitudinalAligner._recompute_chain_moes``.
    """
    moe_cols = [c for c in _acs_moe_columns(source_df.columns) if c in result_df.columns]
    if not moe_cols:
        return result_df

    lineage = _chain_lineage(source_df, crosswalks, geoid_column, weight_method)
    result = result_df.copy()
    for col in moe_cols:
        moe = _usable_moe(source_df[col]).to_numpy()
        frame = lineage.assign(moe=moe[lineage['orig'].to_numpy()])
        frame['contribution'] = frame['coef'] * frame['moe']
        combined = _rss_over_sources(frame, 'contribution', 'geoid', 'orig')
        # A missing/unusable original MOE with a nonzero coefficient makes its
        # target's MOE missing (#1945), as in a single transform.
        missing_targets = frame.loc[
            frame['moe'].isna() & frame['coef'].ne(0), 'geoid'
        ].unique()
        combined[combined.index.isin(missing_targets)] = float('nan')
        result[col] = result[geoid_column].map(combined)
    return result


# =============================================================================
# CROSSWALK PROCESSOR
# =============================================================================

class CrosswalkProcessor:
    """
    Processor for applying crosswalks to transform data between Census years.

    This class handles the logic of transforming data from one boundary
    vintage to another, accounting for splits, merges, and complex changes.

    Attributes:
        crosswalk_df: The crosswalk DataFrame with relationships
        source_year: Source boundary year
        target_year: Target boundary year
        geography_level: Geographic level being processed
    """

    def __init__(
        self,
        crosswalk_df: pd.DataFrame,
        source_year: int,
        target_year: int,
        geography_level: str
    ):
        """
        Initialize the processor with a crosswalk.

        Args:
            crosswalk_df: DataFrame from get_crosswalk()
            source_year: Source Census year
            target_year: Target Census year
            geography_level: Geographic level ('tract', 'county', etc.)
        """
        self.crosswalk_df = crosswalk_df
        self.source_year = source_year
        self.target_year = target_year
        self.geography_level = geography_level

        # Build lookup dictionaries for efficient processing
        self._build_lookups()

    def _build_lookups(self) -> None:
        """Build lookup dictionaries for efficient crosswalk processing."""
        # Source to targets mapping
        self.source_to_targets = {}
        for _, row in self.crosswalk_df.iterrows():
            source = row['source_geoid']
            target = row['target_geoid']
            weight = row.get('area_weight', 1.0)

            if source not in self.source_to_targets:
                self.source_to_targets[source] = []
            self.source_to_targets[source].append({
                'target_geoid': target,
                'area_weight': weight
            })

        # Target to sources mapping (for aggregation)
        self.target_to_sources = {}
        for _, row in self.crosswalk_df.iterrows():
            source = row['source_geoid']
            target = row['target_geoid']
            weight = row.get('area_weight', 1.0)

            if target not in self.target_to_sources:
                self.target_to_sources[target] = []
            self.target_to_sources[target].append({
                'source_geoid': source,
                'area_weight': weight
            })

        log.info(
            f"Built crosswalk lookups: {len(self.source_to_targets)} sources, "
            f"{len(self.target_to_sources)} targets"
        )

    def _material_source_count(self, target_geoid: str) -> int:
        """Count distinct sources that overlap ``target_geoid`` with real land.

        Zero-area (non-material) rows are ignored so a target is only "merged"
        from the sources that actually contribute area to it.
        """
        return len({
            s['source_geoid']
            for s in self.target_to_sources.get(target_geoid, [])
            if is_material_weight(s['area_weight'])
        })

    def get_relationship_type(self, source_geoid: str) -> RelationshipType:
        """
        Determine the relationship type for a source geography.

        Only material relationships (land overlap above
        ``MATERIAL_WEIGHT_THRESHOLD``) are counted: Census relationship files
        list a row for every touching pair, including zero-area water/sliver
        overlaps, and those must not turn a one-to-one tract into a split or a
        merge.

        Args:
            source_geoid: GEOID in source year

        Returns:
            RelationshipType indicating how this geography changed.
            ``UNKNOWN`` when the source GEOID is absent from the crosswalk, or
            has only non-material relationships (never ``ONE_TO_ONE`` in that
            case, which would silently report an unknown unit as "unchanged").
        """
        if source_geoid not in self.source_to_targets:
            log.warning(f"Source GEOID {source_geoid} not found in crosswalk")
            return RelationshipType.UNKNOWN

        material_targets = {
            t['target_geoid']
            for t in self.source_to_targets[source_geoid]
            if is_material_weight(t['area_weight'])
        }

        if not material_targets:
            log.warning(
                f"Source GEOID {source_geoid} has only non-material "
                f"(zero-overlap) relationships"
            )
            return RelationshipType.UNKNOWN

        if len(material_targets) == 1:
            target_geoid = next(iter(material_targets))
            # A single material target shared with other material sources is a
            # merge; otherwise the unit is unchanged.
            if self._material_source_count(target_geoid) > 1:
                return RelationshipType.MERGED
            return RelationshipType.ONE_TO_ONE

        # Several material targets. If any of them also draws material area from
        # another source, this is a many-to-many (partial overlap); otherwise a
        # clean split.
        if any(self._material_source_count(tg) > 1 for tg in material_targets):
            return RelationshipType.PARTIAL_OVERLAP
        return RelationshipType.SPLIT

    def get_geography_change(self, source_geoid: str) -> GeographyChange:
        """
        Get detailed change information for a source geography.

        Args:
            source_geoid: GEOID in source year

        Returns:
            GeographyChange object with relationship details
        """
        relationship_type = self.get_relationship_type(source_geoid)
        targets = self.source_to_targets.get(source_geoid, [])

        return GeographyChange(
            source_geoid=source_geoid,
            relationship_type=relationship_type,
            target_geoids=[t['target_geoid'] for t in targets],
            weights={t['target_geoid']: t['area_weight'] for t in targets}
        )

    def transform(
        self,
        df: pd.DataFrame,
        geoid_column: str = 'GEOID',
        value_columns: Optional[List[str]] = None,
        weight_method: Union[WeightMethod, str] = WeightMethod.AREA,
        aggregation_func: Union[str, Callable] = 'sum',
        intensive_variables: Optional[List[str]] = None,
        carried_coverage: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        Transform data from source boundaries to target boundaries.

        Args:
            df: DataFrame with data in source boundary vintage
            geoid_column: Name of the GEOID column
            value_columns: List of columns to transform. If None, all numeric columns.
            weight_method: Allocation weights for extensive columns. AREA,
                POPULATION and HOUSING use area_weight, population_weight and
                housing_weight, respectively; a missing weight on a matched
                source/target row raises. EQUAL allocates 1/N to each of a
                source's N targets. Strings are converted with
                WeightMethod(value).
            aggregation_func: How to aggregate merged data ('sum', 'mean',
                'weighted_mean'). 'sum' produces extensive totals: if any
                source contributing to a target (a matched row with nonzero
                weight) has a missing value, the target's total is NaN rather
                than the sum of the remaining values (#1945). 'weighted_mean'
                divides by the weight of the rows with a non-missing value, so
                a missing value leaves both the numerator and the denominator;
                a target whose values are all missing is NaN with coverage 0.0.
            intensive_variables: Columns that are intensive (rates, ratios,
                medians, densities, per-capita values). These are area-weighted
                averaged rather than disaggregated by weight, so a split
                preserves the value instead of scaling it down. Columns not
                listed here are treated as extensive (disaggregated).
            carried_coverage: Names of ``<col>_coverage`` columns in *df* that
                an earlier transform step produced, for chaining steps. They
                are not transformed as values; each source row's contribution
                to the new coverage is scaled by its carried coverage, so the
                result reports the share of the original contribution weight
                that had data. Each name must be ``<col>_coverage`` for a value
                column ``<col>``.

        ACS margins of error (#1477): a value column with a Census ACS MOE
        code (``..._NNNM``, see ``_acs_moe_columns``) is never summed as a
        count. With aggregation_func='sum', each source row contributes
        ``w * MOE`` and a target's MOE is the root-sum-of-squares of its
        contributions, sqrt(sum((w * MOE)**2)) (U.S. Census Bureau,
        "Understanding and Using American Community Survey Data", 2020,
        chapter 8, formula (1) for a sum and formula (9) with a fixed share
        ``w``). The approximation assumes independent estimates and fixed
        allocation shares; it ignores covariance between distinct sources and
        allocation uncertainty. Pieces of the same source are not
        independent, so they are added linearly before the
        root-sum-of-squares across distinct sources: two crosswalk rows from
        one source to one target give ``(w1 + w2) * MOE``.
        ``LongitudinalAligner`` applies the same rule over a whole chain, so a
        source split by one step and rejoined by a later step keeps its MOE.
        Separate ``transform`` calls cannot know that their inputs share a
        source: chaining two calls yourself treats rejoined pieces as
        independent and understates the MOE by ``1/sqrt(k)`` for ``k`` equal
        pieces (#2128); use :func:`apply_crosswalk_chain` with the ordered list
        of crosswalks (or ``LongitudinalAligner`` for Census year chains) for a
        multi-step alignment that carries source lineage and keeps the MOE. A
        missing contributing MOE makes the target MOE
        missing, like an estimate (#1945); a non-numeric MOE value (for
        example the Census annotation ``"***"``) or a negative one (a
        Census jam value such as ``-555555555``) counts as missing, with a
        warning, so it never becomes a positive margin. The MOE is
        excluded with a warning when the
        formula does not apply: any other aggregation_func, an MOE or its
        estimate listed in intensive_variables, or a percent MOE
        (``..._NNNPM``), whose uncertainty needs the proportion formula.

        Returns:
            DataFrame with data in target boundary vintage, including a
            <col>_coverage column for each transformed value column: the share
            of its target's contribution weight with non-missing values.
            Intensive coverage uses overlap areas; extensive coverage uses
            weight_method. Targets with no contribution weight have coverage 0.

        Raises:
            ValueError: If geoid_column is absent, the requested weight column
                or a matched AREA/POPULATION/HOUSING row weight is missing, the
                method string is unknown, an intensive merge lacks valid
                absolute areas, an input column already has the name of a
                ``<col>_coverage`` output and is not listed in
                carried_coverage, or a carried_coverage name is not the
                coverage of a value column.
            TypeError: If weight_method is neither a WeightMethod nor a string.
        """
        if isinstance(weight_method, str):
            weight_method = WeightMethod(weight_method)
        elif not isinstance(weight_method, WeightMethod):
            raise TypeError("weight_method must be a WeightMethod or its string value")

        if geoid_column not in df.columns:
            raise ValueError(f"GEOID column '{geoid_column}' not found in DataFrame")

        # Reject input columns that use the reserved internal prefix up front.
        # Every internal helper/metadata column is routed through '__xwalk__'
        # (see below). A user column under that prefix would otherwise be
        # silently overwritten and dropped, or collide with a crosswalk-metadata
        # merge and raise an opaque KeyError. Fail loudly instead of corrupting
        # the caller's data.
        _RESERVED_PREFIX = '__xwalk__'
        reserved_inputs = [
            c for c in df.columns
            if isinstance(c, str) and c.startswith(_RESERVED_PREFIX)
        ]
        if reserved_inputs:
            raise ValueError(
                f"Input columns use the reserved '{_RESERVED_PREFIX}' prefix: "
                f"{reserved_inputs}. This prefix is reserved for internal "
                f"crosswalk bookkeeping; rename these columns before calling "
                f"transform()."
            )

        carried = list(carried_coverage or [])

        # Identify value columns
        if value_columns is None:
            value_columns = df.select_dtypes(include=[np.number]).columns.tolist()
            # Remove GEOID if it's numeric
            if geoid_column in value_columns:
                value_columns.remove(geoid_column)
            # Coverage carried from an earlier step is a fraction, not a count.
            value_columns = [c for c in value_columns if c not in carried]
        else:
            listed_carried = [c for c in value_columns if c in carried]
            if listed_carried:
                raise ValueError(
                    f"Columns {listed_carried} are listed in both value_columns "
                    f"and carried_coverage; carried coverage is not transformed "
                    f"as a value."
                )

        intensive_set = set(intensive_variables or [])

        # ACS margins of error are never summed as counts (#1477). Decide per
        # MOE column whether root-sum-of-squares applies; otherwise exclude it
        # (and any coverage carried for it) with a warning.
        excluded_moes = {}
        for col in _acs_moe_columns(value_columns):
            if col.endswith('PM'):
                excluded_moes[col] = "a percent MOE needs the proportion formula"
            elif aggregation_func != 'sum':
                excluded_moes[col] = f"aggregation_func {aggregation_func!r} is not a sum"
            elif col in intensive_set or col[:-1] + 'E' in intensive_set:
                excluded_moes[col] = "it or its estimate is intensive"
        if excluded_moes:
            log.warning(
                "Excluding ACS margin-of-error columns from the result: %s. "
                "Root-sum-of-squares propagation applies only to sums of "
                "extensive estimates; estimates are unaffected.",
                "; ".join(f"{c} ({why})" for c, why in excluded_moes.items()),
            )
            value_columns = [c for c in value_columns if c not in excluded_moes]
            carried = [
                c for c in carried if c[: -len('_coverage')] not in excluded_moes
            ]
        rss_moes = set(_acs_moe_columns(value_columns))

        # Each value column <col> produces a <col>_coverage output. An input
        # column of that name would be overwritten in the result, or, in a
        # chained step, transformed as a count and then overwritten, so it
        # must either be coverage carried from an earlier step or be renamed.
        coverage_of = {f'{c}_coverage': c for c in value_columns}
        bad_carried = sorted(
            str(c) for c in carried if c not in coverage_of or c not in df.columns
        )
        if bad_carried:
            raise ValueError(
                f"carried_coverage names {bad_carried} are not the <col>_coverage "
                f"column of a transformed value column present in the input."
            )
        clashes = sorted(
            str(c) for c in df.columns if c in coverage_of and c not in carried
        )
        if clashes:
            raise ValueError(
                f"Input columns {clashes} have the names of the <col>_coverage "
                f"outputs of transform(). Rename them, leave the matching value "
                f"columns out of value_columns, or pass them in carried_coverage "
                f"if an earlier transform step produced them."
            )

        log.info(f"Transforming {len(df)} rows with {len(value_columns)} value columns")

        # All internal columns use a reserved prefix so they can never collide
        # with user input columns. A caller's data may legitimately contain a
        # column named 'overlap_area', 'source_area', or even '_inum_rate' /
        # '_iden_rate'; merging crosswalk metadata or creating helper columns
        # under those bare names silently drops the user's columns (or raises a
        # merge-suffix KeyError). Routing every internal name through this
        # prefix isolates crosswalk metadata and computation helpers.
        R = _RESERVED_PREFIX
        c_src, c_tgt, c_aw = f'{R}source_geoid', f'{R}target_geoid', f'{R}area_weight'
        c_ov, c_sa = f'{R}overlap_area', f'{R}source_area'
        c_weight, c_total_weight = f'{R}weight', f'{R}total_weight'

        # Pull the crosswalk columns under reserved names. For intensive columns
        # we also pull whichever absolute-area columns exist so the actual
        # OVERLAP (intersection) area can be reconstructed -- ``area_weight``
        # alone (an overlap/source allocation factor) cannot express an
        # area-weighted mean on a merge (sources of area 1 and 9 can both have
        # area_weight 1). ``overlap_area`` is the intersection area directly;
        # ``source_area * area_weight`` reconstructs it when overlap_area is
        # absent or has gaps (findings: intensive overlap weighting).
        rename_map = {
            'source_geoid': c_src,
            'target_geoid': c_tgt,
            'area_weight': c_aw,
        }
        sel = ['source_geoid', 'target_geoid', 'area_weight']
        weight_column = {
            WeightMethod.POPULATION: 'population_weight',
            WeightMethod.HOUSING: 'housing_weight',
        }.get(weight_method)
        if weight_column is not None:
            if weight_column not in self.crosswalk_df.columns:
                raise ValueError(
                    f"Cannot use {weight_method.name} weighting: the crosswalk "
                    f"is missing the required '{weight_column}' column."
                )
            sel.append(weight_column)
            rename_map[weight_column] = f'{R}{weight_column}'
        has_overlap = 'overlap_area' in self.crosswalk_df.columns
        has_source_area = 'source_area' in self.crosswalk_df.columns
        if intensive_set:
            if has_overlap:
                sel.append('overlap_area')
                rename_map['overlap_area'] = c_ov
            if has_source_area:
                sel.append('source_area')
                rename_map['source_area'] = c_sa

        xwalk = self.crosswalk_df[sel].rename(columns=rename_map)
        merged = df.merge(
            xwalk,
            left_on=geoid_column,
            right_on=c_src,
            how='left',
        )

        # Handle unmatched rows (keep original GEOID).
        unmatched = merged[c_tgt].isna()
        if unmatched.any():
            log.warning(
                f"{unmatched.sum()} rows not found in crosswalk, keeping original GEOIDs"
            )
            merged.loc[unmatched, c_tgt] = merged.loc[unmatched, geoid_column]
            merged.loc[unmatched, c_src] = merged.loc[unmatched, geoid_column]
            merged.loc[unmatched, c_aw] = 1.0

        # Get weight column based on method
        if weight_method == WeightMethod.EQUAL:
            # Count targets, not input rows: repeated source observations must
            # each allocate their full value across the same set of targets.
            target_counts = merged.groupby(c_src, dropna=False)[c_tgt].transform('nunique')
            merged[c_weight] = 1.0 / target_counts
        elif weight_column is not None:
            self._reject_missing_weights(
                merged, weight_column, merged[rename_map[weight_column]].isna() & ~unmatched,
                c_src, c_tgt,
            )
            # Unmatched sources retain their values; matched rows use the
            # requested allocation, including valid zero weights.
            merged[c_weight] = merged[rename_map[weight_column]].where(~unmatched, 1.0)
        else:
            # AREA: unmatched sources were given area_weight 1.0 above, so a
            # missing area_weight here is a matched row with no allocation.
            self._reject_missing_weights(
                merged, 'area_weight', merged[c_aw].isna(), c_src, c_tgt,
            )
            merged[c_weight] = merged[c_aw]

        # Split the value columns into extensive (disaggregated by weight) and
        # intensive (area-weighted averaged). They need fundamentally different
        # math, so handle them on separate paths rather than dividing an
        # already-aggregated extensive result.
        extensive_cols = [
            c for c in value_columns if c in merged.columns and c not in intensive_set
        ]
        intensive_cols = [
            c for c in value_columns if c in merged.columns and c in intensive_set
        ]

        def _coverage_factor(col: str) -> pd.Series:
            # Share of each source row's own value that had data: the coverage
            # carried from an earlier step, or 1/0 for present/missing.
            name = f'{col}_coverage'
            if name in carried:
                return pd.to_numeric(merged[name], errors='coerce').fillna(0.0)
            return merged[col].notna().astype(float)

        # An MOE value that is not a usable margin is missing (#1945), not
        # skipped and not squared into a positive margin: a non-numeric entry
        # such as the Census annotation "***", or a negative number such as a
        # Census jam value (-555555555, -666666666, ...; a margin of error is
        # never negative). Converting it to NaN here lets the missing-
        # contributor rule and coverage below treat it like any missing value.
        for col in extensive_cols:
            if col not in rss_moes:
                continue
            raw = merged[col]
            moe = _usable_moe(raw)
            unusable = raw.notna() & moe.isna()
            if unusable.any():
                log.warning(
                    "ACS margin-of-error column %s has %d non-numeric or negative "
                    "value(s) (Census annotation codes); they are treated as "
                    "missing, so the targets they contribute to have no MOE.",
                    col, int(unusable.sum()),
                )
            merged[col] = moe

        # Apply weights to extensive value columns (for splits/merges). A
        # contributing row is a row with nonzero weight; a missing value on one
        # makes the target total missing (#1945), so mark those rows.
        rss_moe_by_target = {}
        for col in extensive_cols:
            merged[f'{R}weighted_{col}'] = merged[col] * merged[c_weight]
            if col in rss_moes:
                # Each row contributes w * MOE (the column is already float, so
                # large MOEs cannot overflow when squared). Pieces of the same
                # source reaching one target are perfectly correlated, so they
                # add linearly; distinct sources combine by root-sum-of-squares
                # (Census ACS handbook 2020, ch. 8, formulas (1) and (9); see
                # transform's docstring).
                rss_moe_by_target[col] = _rss_over_sources(
                    merged, f'{R}weighted_{col}', c_tgt, c_src,
                )
            merged[f'{R}covered_{col}'] = merged[c_weight] * _coverage_factor(col)
            # weighted_mean denominator: the weight of the rows whose value is
            # present. Carried coverage says how complete a value is, not how
            # much weight it has, so it stays out of the denominator.
            merged[f'{R}present_{col}'] = merged[c_weight].where(merged[col].notna(), 0.0)
            merged[f'{R}missing_{col}'] = merged[col].isna() & merged[c_weight].ne(0)

        # Build the area-weighted numerator/denominator for intensive columns.
        # The area-weighted mean is Sum(value_i * overlap_i) / Sum(overlap_i),
        # computed only over rows with a non-null VALUE so a missing value does
        # not dilute the rate (e.g. [.2, NaN] -> .2, not .1). This matches the
        # areal/tobler intensive formula exactly (see geo.interpolation.areal).
        if intensive_cols:
            overlap_area = self._reconstruct_overlap_area(
                merged, c_ov, c_sa, c_aw, has_overlap, has_source_area,
            )

            # Refusal policy triggers on a true merge -- 2+ DISTINCT source
            # geographies feeding one target -- not on row count. A single
            # source with duplicate rows, or a split, is unambiguous and must
            # never refuse. Count distinct sources per target.
            # An explicit zero allocation is no contribution, even when its
            # optional absolute-area metadata is absent or invalid. Exclude it
            # before deciding whether distinct sources actually merge.
            no_contribution = pd.to_numeric(merged[c_aw], errors='coerce').eq(0)
            distinct_src = merged.loc[~no_contribution].groupby(c_tgt)[c_src].nunique(dropna=False)
            merge_targets = set(distinct_src.index[distinct_src > 1])
            is_merge = merged[c_tgt].isin(merge_targets)

            if overlap_area is None:
                # No absolute-area column available. A merge of 2+ distinct
                # sources CANNOT be area-weighted from the allocation factor,
                # so refuse rather than return a wrong number. A split / 1:1 /
                # single-source (even with duplicate rows) preserves the
                # intensive value regardless of weight, so proceed with unit
                # weights.
                if is_merge.any():
                    raise ValueError(
                        "Cannot area-weight intensive columns "
                        f"{sorted(intensive_set)} on a merge: the crosswalk "
                        "carries only the allocation factor 'area_weight', "
                        "which cannot express an area-weighted mean (sources "
                        "of area 1 and 9 both get weight 1). Supply a crosswalk "
                        "with an 'overlap_area' or 'source_area' column, or "
                        "make an explicit areal interpolation call for the "
                        "intensive columns."
                    )
                areal_w = pd.Series(1.0, index=merged.index)
            else:
                areal_w = overlap_area.astype(float)
                # An unmatched row is a lone self-mapped source; weight 1.0
                # preserves its intensive value.
                areal_w = areal_w.where(~unmatched, 1.0)
                # Contributing merge rows require finite, positive area after
                # reconstruction. Explicit zero allocations are excluded below.
                bad_area = ~(pd.Series(np.isfinite(areal_w), index=areal_w.index) & (areal_w > 0))
                if (bad_area & is_merge & ~unmatched & ~no_contribution).any():
                    raise ValueError(
                        "Cannot area-weight intensive columns "
                        f"{sorted(intensive_set)} on a merge: missing or invalid "
                        "overlap area for one or more sources and no recoverable "
                        "'source_area' x 'area_weight' fallback. Supply a valid "
                        "'overlap_area' (or 'source_area') for every merging "
                        "source, or route intensive columns through areal "
                        "interpolation."
                    )
                # A single source feeding a target preserves its intensive value
                # regardless of area (there is nothing to weight it against), so
                # a non-merge row with an invalid area gets unit weight rather
                # than producing a silent NaN.
                areal_w = areal_w.where(~(bad_area & ~is_merge), 1.0)

            areal_w = areal_w.where(~no_contribution, 0.0)
            merged[f'{R}total_area'] = areal_w

            for col in intensive_cols:
                vals = pd.to_numeric(merged[col], errors='coerce')
                valid = vals.notna() & ~no_contribution
                merged[f'{R}inum_{col}'] = np.where(valid, vals.fillna(0.0) * areal_w, 0.0)
                merged[f'{R}iden_{col}'] = np.where(valid, areal_w, 0.0)
                # Coverage area: the valid overlap area, scaled by any coverage
                # carried from an earlier step.
                merged[f'{R}icov_{col}'] = np.where(
                    valid, areal_w * _coverage_factor(col), 0.0
                )

        # Aggregate by target GEOID.
        agg_dict = {}
        for col in extensive_cols:
            weighted_col = f'{R}weighted_{col}'
            agg_dict[f'{R}covered_{col}'] = (f'{R}covered_{col}', 'sum')
            agg_dict[f'{R}present_{col}'] = (f'{R}present_{col}', 'sum')
            agg_dict[f'{R}missing_{col}'] = (f'{R}missing_{col}', 'any')
            if aggregation_func == 'sum':
                agg_dict[col] = (weighted_col, lambda values: values.sum(min_count=1))
            elif aggregation_func == 'mean':
                agg_dict[col] = (weighted_col, 'mean')
            elif aggregation_func == 'weighted_mean':
                # Will be divided by total weight below.
                agg_dict[col] = (weighted_col, lambda values: values.sum(min_count=1))
            else:
                agg_dict[col] = (weighted_col, aggregation_func)
        for col in intensive_cols:
            agg_dict[f'{R}inum_{col}'] = (f'{R}inum_{col}', 'sum')
            agg_dict[f'{R}iden_{col}'] = (f'{R}iden_{col}', 'sum')
            agg_dict[f'{R}icov_{col}'] = (f'{R}icov_{col}', 'sum')
        if intensive_cols:
            agg_dict[f'{R}total_area'] = (f'{R}total_area', 'sum')

        # Also aggregate weights for weighted_mean calculation.
        agg_dict[c_total_weight] = (c_weight, 'sum')

        # Group and aggregate
        result = merged.groupby(c_tgt).agg(**agg_dict).reset_index()

        # Rename target_geoid back to original column name
        result = result.rename(columns={c_tgt: geoid_column})

        # Extensive weighted_mean normalization (intensive columns are never
        # touched here -- they are computed from their own numerator/denominator
        # below, so 'mean'/'weighted_mean' cannot double-divide a rate).
        # The denominator is the weight of the rows whose value is present, so
        # rows whose value is missing leave both the numerator and the
        # denominator; a target with no non-missing value has a zero
        # denominator and stays NaN.
        if aggregation_func == 'weighted_mean':
            for col in extensive_cols:
                if col in result.columns:
                    present_weight = result[f'{R}present_{col}'].replace(0, np.nan)
                    result[col] = result[col] / present_weight

        # Extensive totals: a target with any missing contributor is missing,
        # not the sum of the contributors that have data (#1945). This matches
        # geo.interpolation.areal.interpolate_areal for extensive variables.
        if aggregation_func == 'sum':
            for col in extensive_cols:
                if col in rss_moes:
                    result[col] = result[geoid_column].map(rss_moe_by_target[col])
                result.loc[result[f'{R}missing_{col}'].astype(bool), col] = np.nan

        # Coverage is the non-missing contribution weight / total target weight.
        drop_cols = [c_total_weight, f'{R}total_area']
        for col in extensive_cols:
            covered = f'{R}covered_{col}'
            result[f'{col}_coverage'] = (
                result[covered] / result[c_total_weight].replace(0, np.nan)
            ).fillna(0.0)
            drop_cols += [covered, f'{R}present_{col}', f'{R}missing_{col}']
        for col in intensive_cols:
            # Intensive area-weighted mean: numerator / denominator.
            inum, iden, icov = f'{R}inum_{col}', f'{R}iden_{col}', f'{R}icov_{col}'
            if inum in result.columns and iden in result.columns:
                with np.errstate(invalid='ignore', divide='ignore'):
                    result[col] = result[inum] / result[iden].replace(0, np.nan)
                result[f'{col}_coverage'] = (
                    result[icov] / result[f'{R}total_area'].replace(0, np.nan)
                ).fillna(0.0)
                drop_cols += [inum, iden, icov]

        # Drop helper columns
        result = result.drop(columns=drop_cols, errors='ignore')

        log.info(f"Transformed to {len(result)} rows in target vintage")
        return result

    @staticmethod
    def _reject_missing_weights(
        merged: pd.DataFrame,
        weight_column: str,
        missing_weight: pd.Series,
        c_src: str,
        c_tgt: str,
    ) -> None:
        """Raise naming each matched source/target pair that lacks a weight."""
        if not missing_weight.any():
            return
        rows = merged.loc[missing_weight, [c_src, c_tgt]].drop_duplicates()
        rows = rows.rename(columns={c_src: 'source_geoid', c_tgt: 'target_geoid'})
        raise ValueError(
            f"Missing '{weight_column}' for matched source/target rows: "
            f"{rows.to_dict('records')}"
        )

    @staticmethod
    def _reconstruct_overlap_area(
        merged: pd.DataFrame,
        c_ov: str,
        c_sa: str,
        c_aw: str,
        has_overlap: bool,
        has_source_area: bool,
    ) -> Optional[pd.Series]:
        """Reconstruct the per-row overlap (intersection) area for intensive
        area-weighting.

        The area-weighted mean weights each source by its ACTUAL overlap with
        the target. Precedence:

        1. ``overlap_area`` (the intersection area) is used directly.
        2. Where ``overlap_area`` is missing -- or absent entirely -- fall back
           to ``source_area * area_weight``: ``area_weight`` is the
           overlap/source allocation fraction, so the product reconstructs the
           intersection area. This is what makes a partial overlap (area_weight
           < 1) weight correctly instead of using the whole source area.

        Returns a float Series of overlap areas, or ``None`` when neither an
        overlap area nor a reconstructible source_area x area_weight is
        available (the caller then applies the distinct-source refusal policy).
        """
        aw = pd.to_numeric(merged[c_aw], errors='coerce') if c_aw in merged.columns else None
        sa = (
            pd.to_numeric(merged[c_sa], errors='coerce')
            if (has_source_area and c_sa in merged.columns)
            else None
        )

        def _valid(s: pd.Series) -> pd.Series:
            # A usable area is finite AND strictly positive. NaN, +inf, -inf,
            # zero, and negative are all invalid: none can serve as an
            # area weight or as a reconstruction input.
            return pd.Series(np.isfinite(s), index=s.index) & (s > 0)

        # source_area * area_weight reconstructs the intersection area, but only
        # where BOTH inputs are valid; where either is invalid the product is
        # garbage and must stay NaN so the caller's recover-else-reject policy
        # fires rather than trusting a bad number.
        fallback = None
        if sa is not None and aw is not None:
            fallback = (sa * aw).where(_valid(sa) & _valid(aw))

        if has_overlap and c_ov in merged.columns:
            ov = pd.to_numeric(merged[c_ov], errors='coerce')
            # Trust overlap_area only where it is itself valid (finite, > 0); a
            # present-but-invalid value (0, negative, +/-inf) is a gap to fill
            # from the reconstruction, not a number to use directly.
            ov = ov.where(_valid(ov))
            if fallback is not None:
                ov = ov.where(ov.notna(), fallback)
            return ov

        if fallback is not None:
            return fallback

        return None


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================

def apply_crosswalk(
    df: pd.DataFrame,
    source_year: int = 2010,
    target_year: int = 2020,
    geography_level: str = 'tract',
    state_fips: Optional[str] = None,
    geoid_column: str = 'GEOID',
    value_columns: Optional[List[str]] = None,
    weight_method: Union[WeightMethod, str] = WeightMethod.AREA,
    aggregation_func: Union[str, Callable] = 'sum',
    intensive_variables: Optional[List[str]] = None,
    carried_coverage: Optional[List[str]] = None,
) -> pd.DataFrame:
    """
    Apply a crosswalk to transform data from one boundary vintage to another.

    This is the main function for transforming data between Census years.
    It handles all relationship types (unchanged, splits, merges) automatically.
    ACS margin-of-error columns (``..._NNNM``) are combined by
    root-sum-of-squares of ``w * MOE`` with aggregation_func='sum', or
    excluded with a warning where that formula does not apply (#1477; see
    CrosswalkProcessor.transform).

    .. warning::
        Chaining this call yourself across more than one step (e.g.
        ``2000->2010`` then ``2010->2020``) **understates ACS margins of
        error**: the second call treats the pieces of a source split by the
        first call as independent and combines them by root-sum-of-squares
        instead of adding them linearly (#2128). Use
        :func:`apply_crosswalk_chain` (or
        :class:`~siege_utilities.geo.timeseries.longitudinal_data.LongitudinalAligner`
        for Census year chains) for a multi-step alignment that carries source
        lineage and propagates the MOE correctly.

    Args:
        df: DataFrame with data in source boundary vintage
        source_year: Source Census year (e.g., 2010)
        target_year: Target Census year (e.g., 2020)
        geography_level: Geographic level ('tract', 'block_group', 'county')
        state_fips: Optional state FIPS to filter crosswalk
        geoid_column: Name of the GEOID column in df
        value_columns: List of columns to transform. If None, all numeric columns.
        weight_method: WeightMethod or its string value for splits/merges.
            POPULATION/HOUSING require the corresponding crosswalk weight column
            and non-missing weights for matched rows.
        aggregation_func: How to aggregate data ('sum', 'mean', 'weighted_mean').
            With 'sum', a target with any missing contributing value is NaN.
        intensive_variables: Rate/ratio columns to area-weight average instead
            of disaggregating and summing.
        carried_coverage: <col>_coverage columns produced by an earlier step,
            for chaining (see transform).

    Returns:
        DataFrame with data transformed to target boundary vintage, including
        <col>_coverage for each transformed column (see transform).

    Example:
        # Transform 2010 income data to 2020 tracts
        df_2020 = apply_crosswalk(
            df=income_2010,
            source_year=2010,
            target_year=2020,
            geography_level='tract',
            state_fips='06',  # California
            value_columns=['median_income', 'total_population'],
            intensive_variables=['median_income'],
        )
    """
    # Get crosswalk
    crosswalk_df = get_crosswalk(
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level,
        state_fips=state_fips
    )

    # Create processor
    processor = CrosswalkProcessor(
        crosswalk_df=crosswalk_df,
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level
    )

    # Transform
    return processor.transform(
        df=df,
        geoid_column=geoid_column,
        value_columns=value_columns,
        weight_method=weight_method,
        aggregation_func=aggregation_func,
        intensive_variables=intensive_variables,
        carried_coverage=carried_coverage,
    )


def apply_crosswalk_chain(
    df: pd.DataFrame,
    crosswalks: List[pd.DataFrame],
    *,
    geoid_column: str = 'GEOID',
    value_columns: Optional[List[str]] = None,
    weight_method: Union[WeightMethod, str] = WeightMethod.AREA,
    aggregation_func: Union[str, Callable] = 'sum',
    intensive_variables: Optional[List[str]] = None,
) -> pd.DataFrame:
    """Apply an ordered chain of crosswalks and propagate ACS MOE correctly.

    Chaining :func:`apply_crosswalk` yourself (``2000->2010`` then
    ``2010->2020``) understates the ACS margin of error: the second call sees
    the two pieces of a source split by the first call as two *independent*
    sources and combines them by root-sum-of-squares, when pieces of one
    original estimate are perfectly correlated and must add linearly. For a
    tract with MOE 10 split 50/50 and rejoined, the naive chain gives 7.071
    instead of 10 (an understatement of ``1/sqrt(k)`` for ``k`` equal pieces,
    #2128).

    This applies each crosswalk in order (threading ``<col>_coverage`` between
    steps, exactly like :class:`~siege_utilities.geo.timeseries.longitudinal_data.LongitudinalAligner`),
    then recomputes every ACS MOE column (``..._NNNM``) once over the **whole**
    chain: the chain's allocation weights are composed into one coefficient per
    (original row, final target), pieces of one original source add linearly,
    and distinct original sources combine by root-sum-of-squares. Values and
    coverage are those produced by the per-step transforms; only the MOE
    columns are corrected.

    Use this instead of two manual :func:`apply_crosswalk` calls whenever the
    frame carries ACS MOE columns and the chain has more than one step. For
    Census decennial-year chains, :class:`LongitudinalAligner` fetches the
    crosswalks for you and applies the same correction; this function is the
    explicit-crosswalk form (e.g. a ``2000->2010`` table you supply yourself).

    Args:
        df: DataFrame in the first crosswalk's source vintage.
        crosswalks: Ordered list of crosswalk DataFrames, each with
            ``source_geoid``, ``target_geoid`` and the weight column(s) the
            chosen ``weight_method`` needs. The first table's sources must match
            ``df``'s GEOIDs; each table's targets feed the next table's sources.
        geoid_column: Name of the GEOID column in *df*.
        value_columns: Columns to transform (``None`` = all numeric, as in
            :func:`apply_crosswalk`). ACS MOE columns are detected by code.
        weight_method: Allocation weights for extensive columns (and the MOE
            recomputation's coefficients). Must be the same across the chain.
        aggregation_func: As in :func:`apply_crosswalk`. The MOE recomputation
            applies to ``'sum'`` (the Census sum formula); other functions
            exclude ACS MOE columns per :meth:`CrosswalkProcessor.transform`.
        intensive_variables: Rate/ratio columns to area-weight average.

    Returns:
        DataFrame in the final crosswalk's target vintage, with chain-correct
        ACS MOE columns and ``<col>_coverage`` columns.

    Raises:
        ValueError: If *crosswalks* is empty, or a crosswalk lacks the weight
            column the ``weight_method`` needs. Per-step errors from
            :meth:`CrosswalkProcessor.transform` propagate.
    """
    if not crosswalks:
        raise ValueError("crosswalks must be a non-empty ordered list of crosswalk DataFrames")

    if isinstance(weight_method, str):
        weight_method = WeightMethod(weight_method)
    elif not isinstance(weight_method, WeightMethod):
        raise TypeError("weight_method must be a WeightMethod or its string value")

    current = df
    carried: List[str] = []
    for crosswalk_df in crosswalks:
        processor = CrosswalkProcessor(
            crosswalk_df=crosswalk_df,
            source_year=0,
            target_year=0,
            geography_level='chain',
        )
        carry_kwargs = {'carried_coverage': carried} if carried else {}
        current = processor.transform(
            df=current,
            geoid_column=geoid_column,
            value_columns=value_columns,
            weight_method=weight_method,
            aggregation_func=aggregation_func,
            intensive_variables=intensive_variables,
            **carry_kwargs,
        )
        carried = [c for c in current.columns if isinstance(c, str) and c.endswith('_coverage')]

    # Step-by-step, pieces of one original source that rejoin in a later step
    # look like distinct sources; recompute the MOEs over the whole chain so
    # they add linearly (#2128). Only the sum formula propagates ACS MOE.
    if len(crosswalks) > 1 and aggregation_func == 'sum':
        current = _recompute_chain_moes_over_crosswalks(
            df, current, crosswalks, geoid_column, weight_method,
        )
    return current


def normalize_to_year(
    df: pd.DataFrame,
    data_year: int,
    target_year: int = 2020,
    geography_level: str = 'tract',
    state_fips: Optional[str] = None,
    geoid_column: str = 'GEOID',
    value_columns: Optional[List[str]] = None,
    weight_method: Union[WeightMethod, str] = WeightMethod.AREA,
    intensive_variables: Optional[List[str]] = None,
    carried_coverage: Optional[List[str]] = None,
) -> pd.DataFrame:
    """
    Normalize data to a specific boundary year.

    Applies a supported forward crosswalk from data_year to target_year.
    Backward normalization is not supported: relationship files are not
    inverted. Only 2010->2020 is available for tract, block_group, and county.
    Equal years return a copy without looking up a crosswalk.

    Args:
        df: DataFrame with data
        data_year: Year of the data's boundaries
        target_year: Year to normalize to (default: 2020)
        geography_level: Geographic level
        state_fips: Optional state FIPS filter
        geoid_column: Name of GEOID column
        value_columns: Columns to transform
        weight_method: WeightMethod or its string value for extensive columns
            (default: AREA).
            POPULATION/HOUSING require the corresponding crosswalk weight column.
        intensive_variables: Rate/ratio columns to area-weight average instead
            of disaggregating and summing. Requires absolute areas on merges.
        carried_coverage: <col>_coverage columns already in df from an
            earlier crosswalk step, such as a transform with your own
            2000 to 2010 table (see CrosswalkProcessor.transform).

    Returns:
        DataFrame normalized to target year boundaries, including <col>_coverage
        for each transformed column. If data_year equals target_year, returns
        an unchanged copy.

    Raises:
        ValueError: "Backward normalization is not supported: <data_year>-><target_year>"
            before crosswalk lookup when data_year > target_year. Other unavailable
            transitions or geographies are rejected by the crosswalk client.

    Example:
        # Normalize mixed-year data to 2020 boundaries
        df_normalized = normalize_to_year(
            df=old_data,
            data_year=2010,
            target_year=2020,
            geography_level='tract'
        )
    """
    if data_year == target_year:
        log.info(f"Data already in {target_year} boundaries, no transformation needed")
        return df.copy()

    if data_year > target_year:
        raise ValueError(
            f"Backward normalization is not supported: {data_year}->{target_year}"
        )

    return apply_crosswalk(
        df=df,
        source_year=data_year,
        target_year=target_year,
        geography_level=geography_level,
        state_fips=state_fips,
        geoid_column=geoid_column,
        value_columns=value_columns,
        weight_method=weight_method,
        intensive_variables=intensive_variables,
        carried_coverage=carried_coverage,
    )


def identify_boundary_changes(
    source_year: int = 2010,
    target_year: int = 2020,
    geography_level: str = 'tract',
    state_fips: Optional[str] = None
) -> pd.DataFrame:
    """
    Identify and summarize boundary changes between Census years.

    Returns a DataFrame showing how each source geography changed,
    useful for understanding the extent of boundary changes in an area.

    Args:
        source_year: Source Census year
        target_year: Target Census year
        geography_level: Geographic level
        state_fips: Optional state FIPS filter

    Returns:
        DataFrame with columns:
        - source_geoid: GEOID in source year
        - relationship_type: Type of change (unchanged, split, merged)
        - num_targets: Number of target GEOIDs this maps to
        - target_geoids: List of target GEOIDs (as string)

    Example:
        # See which California tracts changed
        changes = identify_boundary_changes(
            source_year=2010,
            target_year=2020,
            geography_level='tract',
            state_fips='06'
        )

        # Filter to just splits
        splits = changes[changes['relationship_type'] == 'split']
    """
    crosswalk_df = get_crosswalk(
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level,
        state_fips=state_fips
    )

    processor = CrosswalkProcessor(
        crosswalk_df=crosswalk_df,
        source_year=source_year,
        target_year=target_year,
        geography_level=geography_level
    )

    # Get unique source GEOIDs
    source_geoids = crosswalk_df['source_geoid'].unique()

    results = []
    for source_geoid in source_geoids:
        change = processor.get_geography_change(source_geoid)
        results.append({
            'source_geoid': source_geoid,
            'relationship_type': change.relationship_type.value,
            'num_targets': change.num_targets,
            'target_geoids': ','.join(change.target_geoids)
        })

    return pd.DataFrame(results)


def get_split_tracts(
    source_year: int = 2010,
    target_year: int = 2020,
    state_fips: Optional[str] = None
) -> pd.DataFrame:
    """
    Get a list of tracts that were split between Census years.

    Args:
        source_year: Source Census year
        target_year: Target Census year
        state_fips: Optional state FIPS filter

    Returns:
        DataFrame with split tracts and their target tracts
    """
    changes = identify_boundary_changes(
        source_year=source_year,
        target_year=target_year,
        geography_level='tract',
        state_fips=state_fips
    )

    return changes[changes['relationship_type'] == 'split'].copy()


def get_merged_tracts(
    source_year: int = 2010,
    target_year: int = 2020,
    state_fips: Optional[str] = None
) -> pd.DataFrame:
    """
    Get a list of tracts that were merged between Census years.

    Args:
        source_year: Source Census year
        target_year: Target Census year
        state_fips: Optional state FIPS filter

    Returns:
        DataFrame with merged tracts and their resulting tract
    """
    changes = identify_boundary_changes(
        source_year=source_year,
        target_year=target_year,
        geography_level='tract',
        state_fips=state_fips
    )

    return changes[changes['relationship_type'] == 'merged'].copy()
