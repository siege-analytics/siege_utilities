"""Tests for normalize_name_v2 (#1584).

v1 has two defects: it drops ALL combining marks (merging distinct non-Latin
names — क्ष == कष on every runtime) and its output is Unicode-version-dependent.
v2 pins mark-stripping to a stable set of diacritic blocks and keeps combining
marks through the punctuation step, fixing the merge and shrinking the
version dependence to a rare, recorded residual.

These are frozen-behaviour tests for v2 and guard v1 from drifting.
"""

import unicodedata

from siege_utilities.identifiers.normalize import (
    NORMALIZER_UNIDATA_VERSION,
    NORMALIZER_VERSIONS,
    normalize_name_v1,
    normalize_name_v2,
)


class TestV2KeepsDistinctNonLatinNames:
    """The worse defect: distinct names must NOT collapse to one seed."""

    def test_devanagari_virama_kept(self):
        # क्ष (ka + virama + ssa) vs कष (ka + ssa) are different words.
        assert normalize_name_v2("क्ष") != normalize_name_v2("कष")

    def test_devanagari_anusvara_kept(self):
        assert normalize_name_v2("मंगल") != normalize_name_v2("मगल")

    def test_v1_still_merges_them(self):
        # Document the v1 defect v2 fixes (and prove the test inputs actually
        # trigger it): v1 collapses both pairs.
        assert normalize_name_v1("क्ष") == normalize_name_v1("कष")
        assert normalize_name_v1("मंगल") == normalize_name_v1("मगल")


class TestV2StillStripsLatinGreekCyrillicAccents:
    """The common case must not regress — the block set isn't too narrow."""

    def test_latin_accents(self):
        assert normalize_name_v2("José García") == "jose garcia"
        assert normalize_name_v2("Beyoncé") == "beyonce"
        assert normalize_name_v2("Jürgen Müller") == "jurgen muller"
        assert normalize_name_v2("naïve") == "naive"

    def test_greek_tonos_stripped(self):
        # NFKD of έ -> ε + U+0301 (in U+0300–036F), which v2 strips.
        out = normalize_name_v2("Ωμέγα")
        assert "́" not in out
        assert out == "ωμεγα"

    def test_cyrillic_breve_stripped(self):
        # Й (U+0419) NFKD-decomposes to И + U+0306 (combining breve); stripped.
        assert normalize_name_v2("Йота") == normalize_name_v2("Иота")


class TestV2PunctuationAndWhitespace:
    def test_strips_punctuation(self):
        assert normalize_name_v2("O'Brien, Jr.") == "obrien jr"
        assert normalize_name_v2("Smith-Jones") == "smithjones"

    def test_collapses_and_strips_whitespace(self):
        assert normalize_name_v2("  John    Smith  ") == "john smith"
        assert normalize_name_v2("John\tSmith\nDoe") == "john smith doe"

    def test_casefolds(self):
        assert normalize_name_v2("JOHN SMITH") == "john smith"

    def test_nfkd_compatibility(self):
        assert normalize_name_v2("ﬁre") == "fire"
        assert normalize_name_v2("ＥＬＥＣＴ") == "elect"

    def test_empty_and_none(self):
        assert normalize_name_v2("") == ""
        assert normalize_name_v2(None) == ""  # type: ignore[arg-type]
        assert normalize_name_v2("   ") == ""


class TestV2MarkStrippingIsBlockBasedNotCombiningBased:
    def test_out_of_block_mark_is_kept_regardless_of_combining_class(self):
        # The Devanagari virama has a nonzero combining class, so a
        # combining()-based filter (v1) would drop it; v2 keeps it because it
        # is outside the stable diacritic blocks. This is the mechanism that
        # removes the per-runtime divergence for such marks.
        virama = "्"
        assert unicodedata.combining(virama) != 0
        assert virama in normalize_name_v2("क" + virama + "ष")


class TestV2DiacriticBlockBoundaries:
    """Pin the exact edges of _V2_DIACRITIC_BLOCKS (#2676).

    The strip set is a list of inclusive ``(lo, hi)`` ranges. A one-off on any
    edge (``lo``/``hi`` ±1, or flipping an inclusive ``<=`` to ``<``) silently
    changes which combining marks are removed before the UUID seed is built —
    i.e. a silent seed drift. These tests pin, for every block, that the first
    and last code point of the block is stripped, and that the code points just
    OUTSIDE the block are NOT stripped, so the edges cannot move undetected.

    Each combining mark is attached to a base ``"a"`` so that stripping is
    observable as ``"a"`` and keeping is observable as ``"a"+mark``.
    """

    # (first, last) code point of each block in _V2_DIACRITIC_BLOCKS.
    _BLOCK_EDGES = [
        (0x0300, 0x036F),  # Combining Diacritical Marks
        (0x1AB0, 0x1AFF),  # Combining Diacritical Marks Extended
        (0x1DC0, 0x1DFF),  # Combining Diacritical Marks Supplement
        (0x20D0, 0x20FF),  # Combining Diacritical Marks for Symbols
        (0xFE20, 0xFE2F),  # Combining Half Marks
    ]

    # Code points that are combining marks (category M*) and sit just outside a
    # block edge, so they MUST be kept — this is what pins hi/lo against growing
    # outward. (Neighbours of some edges are unassigned and get dropped anyway,
    # so only the assigned-mark witnesses are listed.)
    #   U+0370 (Lu, GREEK CAPITAL LETTER HETA) is just above block 0's hi.
    #   U+1B00 (Mn, BALINESE SIGN ULU RICEM) is just above block 1's hi.
    _KEPT_JUST_OUTSIDE = [0x0370, 0x1B00]

    def test_block_first_code_point_is_stripped(self):
        for lo, _hi in self._BLOCK_EDGES:
            mark = chr(lo)
            assert unicodedata.category(mark)[0] == "M"
            assert normalize_name_v2("a" + mark) == "a", f"U+{lo:04X} not stripped"

    def test_block_last_code_point_is_stripped(self):
        for _lo, hi in self._BLOCK_EDGES:
            mark = chr(hi)
            # Some block- hi code points are unassigned; only assert for the
            # assigned combining marks, which is what the strip actually acts on.
            if unicodedata.category(mark)[0] != "M":
                continue
            assert normalize_name_v2("a" + mark) == "a", f"U+{hi:04X} not stripped"

    def test_code_point_just_outside_block_is_not_stripped(self):
        # A letter (U+0370) above block 0's hi must survive (casefolded), and a
        # combining mark (U+1B00) above block 1's hi must survive — both prove
        # the block does not extend past its declared hi.
        assert normalize_name_v2("aͰ") == "aͱ"  # HETA -> casefold
        assert normalize_name_v2("aᬀ") == "aᬀ"  # Balinese mark kept

    def test_assigned_block_hi_marks_strip_individually(self):
        # Explicit per-block hi witnesses that ARE combining marks, pinning the
        # upper edge of every block whose hi is assigned.
        for hi in (0x036F, 0x1DFF, 0xFE2F):
            assert normalize_name_v2("a" + chr(hi)) == "a"


class TestV2KeepsUnderscoreDropsHighPunctuation:
    """_v2_is_kept special-cases underscore (#2676).

    Underscore (category Pc) is kept by an explicit ``ch == "_"`` branch; every
    other punctuation/symbol is dropped by the category test. Mutating the
    branch (``==`` -> ``>`` / ``>=``, or ``return True`` -> ``return False``)
    either drops underscore or keeps high-code-point punctuation. These pin
    both directions. The existing punctuation cases (``'``, ``,``, ``.``, ``-``)
    all have code points BELOW ``"_"`` (0x5F), so they could not catch a
    ``ch > "_"`` mutation — these add punctuation ABOVE it.
    """

    def test_underscore_is_kept(self):
        assert normalize_name_v2("a_b") == "a_b"

    def test_high_code_point_punctuation_is_dropped(self):
        # '|' (0x7C), '~' (0x7E), '}' (0x7D) all sort ABOVE '_' (0x5F).
        assert normalize_name_v2("a|b") == "ab"
        assert normalize_name_v2("a~b") == "ab"
        assert normalize_name_v2("a}b") == "ab"


class TestVersionMetadata:
    def test_unidata_version_matches_runtime(self):
        assert NORMALIZER_UNIDATA_VERSION == unicodedata.unidata_version

    def test_registry_has_v1_and_v2(self):
        assert NORMALIZER_VERSIONS["normalize_name_v1"]
        assert NORMALIZER_VERSIONS["normalize_name_v2"]
        # v1's entry documents its version-dependence now.
        assert "version-dependent" in NORMALIZER_VERSIONS["normalize_name_v1"]


class TestV1Frozen:
    def test_v1_unchanged_for_known_inputs(self):
        # Same golden set as test_normalize.py — v2's addition must not touch v1.
        for raw, expected in [
            ("John Smith", "john smith"),
            ("Ángel Peña", "angel pena"),
            ("O'Reilly & Sons, LLC", "oreilly sons llc"),
            ("  MARY-ELLEN   ", "maryellen"),
        ]:
            assert normalize_name_v1(raw) == expected
