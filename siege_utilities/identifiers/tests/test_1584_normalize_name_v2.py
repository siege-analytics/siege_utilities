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
