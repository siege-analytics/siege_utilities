"""
Name, phone and address normalization functions for use as stable seeds to
UUID5 generators.

Each version is pinned forever — consumers record which version was used
to seed a given entity, and any change that would alter output for any
input is a correctness violation (would drift UUIDs).

New normalization behavior goes in a new version (normalize_name_v2...),
never as a modification to an existing version. The consumer's
``entity_identifiers`` table (or equivalent) should carry a
``canonical_seed_version`` column so the pinning is explicit.
"""

import re
import unicodedata

# The runtime's Unicode database version. normalize_name_v1 and _v2 read it
# (NFKD / casefold / category), so a seed is only reproducible on a worker with
# the same Unicode version. Consumers SHOULD record this alongside each seed
# (e.g. a canonical_seed_unidata_version column) so a cross-version seed is
# detectable rather than a silent UUID drift (#1584).
NORMALIZER_UNIDATA_VERSION: str = unicodedata.unidata_version

NORMALIZER_VERSIONS: dict[str, str] = {
    "normalize_name_v1": (
        "Initial version. Unicode NFKD decomposition with combining-mark "
        "removal, locale-independent casefold, strip non-word punctuation "
        "while preserving word characters and whitespace, collapse "
        "multi-whitespace to single space, strip leading/trailing whitespace. "
        "⚠️ Output is Unicode-version-dependent: it uses unicodedata.combining, "
        "casefold and re's \\w, so a code point whose assignment/casefold/mark "
        "class changed across the supported Pythons (3.11=U14.0 .. 3.14=U16.0) "
        "can normalize differently per worker, and combining-mark removal drops "
        "Mn letters (Devanagari virama/anusvara, Arabic harakat), merging "
        "distinct non-Latin names. Fixed in normalize_name_v2; see "
        "NORMALIZER_UNIDATA_VERSION. Frozen — do not modify."
    ),
    "normalize_name_v2": (
        "Pins the mark-stripping behaviour to a version-STABLE set of "
        "combining-diacritic Unicode blocks (U+0300–036F etc.; see "
        "_V2_DIACRITIC_BLOCKS) instead of unicodedata.combining(), so (a) "
        "Latin/Greek/Cyrillic accents still strip (café->cafe) while (b) "
        "Indic/Arabic combining marks that are letters in their own right are "
        "KEPT, so क्ष and कष stay distinct. Punctuation stripping keeps letters, "
        "numbers and combining marks (category L/N/M) and underscore, so those "
        "marks survive that step too. NFKD + casefold remain; the residual "
        "Unicode-version dependence is limited to code points first assigned in "
        "U15/16 (near-absent in person names) and is detectable via "
        "NORMALIZER_UNIDATA_VERSION recorded with the seed. Frozen once "
        "released — new behaviour goes in normalize_name_v3."
    ),
    "normalize_phone_v1": (
        "Initial version. Drop a trailing extension (x, ext, extension), keep "
        "ASCII digits only, drop a leading US country code 1 when the result "
        "has 11 digits; fewer than 7 digits is empty."
    ),
    "normalize_address_v1": (
        "Initial version. Components normalized separately: NFKD with "
        "combining marks removed, casefold, punctuation to spaces, collapse "
        "whitespace. Street: USPS street-suffix and directional "
        "abbreviations, unit designators (#, apt, unit, suite, ...) unified "
        "to 'unit', with a repeated 'unit' (as in 'Apt #2') kept once. "
        "State: US state names, DC and Puerto Rico to postal codes. Postal "
        "code: first five digits, zero-padded. Joined with ' | '. Known gaps: "
        "other territory names (Guam, US Virgin Islands, ...) and 'D.C.' are "
        "not mapped to their codes, and a non-US postal code keeps only its "
        "digits, so two different Canadian or UK codes can compare equal."
    ),
}


_PUNCTUATION_RE = re.compile(r"[^\w\s]", flags=re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")
_NON_DIGIT_RE = re.compile(r"[^0-9]")
_PHONE_EXTENSION_RE = re.compile(r"\s*(?:extension|ext\.?|x)\s*\d+\s*$", flags=re.IGNORECASE)
_ADDRESS_PUNCTUATION_RE = re.compile(r"[^\w\s]|_", flags=re.UNICODE)

# USPS Publication 28 standard abbreviations (common subset) for the street
# line. Frozen for v1.
_STREET_ABBREVIATIONS: dict[str, str] = {
    # Street suffixes
    "alley": "aly", "avenue": "ave", "av": "ave", "boulevard": "blvd",
    "circle": "cir", "court": "ct", "drive": "dr", "expressway": "expy",
    "freeway": "fwy", "highway": "hwy", "lane": "ln", "parkway": "pkwy",
    "place": "pl", "plaza": "plz", "road": "rd", "square": "sq",
    "street": "st", "terrace": "ter", "trail": "trl", "turnpike": "tpke",
    # Directionals
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
    # Unit designators, unified so "#2", "Apt 2" and "Suite 2" compare equal
    "apartment": "unit", "apt": "unit", "suite": "unit", "ste": "unit",
    "unit": "unit", "room": "unit", "rm": "unit", "no": "unit",
}
# US state, DC and territory names to USPS postal codes, for the state field
# only. Frozen for v1.
_STATE_CODES: dict[str, str] = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct",
    "delaware": "de", "florida": "fl", "georgia": "ga", "hawaii": "hi",
    "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me",
    "maryland": "md", "massachusetts": "ma", "michigan": "mi",
    "minnesota": "mn", "mississippi": "ms", "missouri": "mo",
    "montana": "mt", "nebraska": "ne", "nevada": "nv", "ohio": "oh",
    "oklahoma": "ok", "oregon": "or", "pennsylvania": "pa", "tennessee": "tn",
    "texas": "tx", "utah": "ut", "vermont": "vt", "virginia": "va",
    "washington": "wa", "wisconsin": "wi", "wyoming": "wy",
    "new hampshire": "nh", "new jersey": "nj", "new mexico": "nm",
    "new york": "ny", "north carolina": "nc", "north dakota": "nd",
    "rhode island": "ri", "south carolina": "sc", "south dakota": "sd",
    "west virginia": "wv", "district of columbia": "dc", "puerto rico": "pr",
}

__all__ = [
    "NORMALIZER_UNIDATA_VERSION",
    "normalize_address_v1",
    "normalize_name_v1",
    "normalize_name_v2",
    "normalize_phone_v1",
]


def normalize_name_v1(name: str) -> str:
    """
    Normalize a human-readable name to a stable seed string.

    Rules (v1, frozen):
    - NFKD decomposition, drop Unicode combining marks (strips accents)
    - Casefold (lowercase; locale-independent)
    - Strip punctuation except word characters and whitespace
    - Collapse multi-whitespace to single space
    - Strip leading/trailing whitespace

    Returns an empty string if input is ``None`` or empty after
    normalization. Consumers that need a fallback seed ladder should
    detect empty output and fall through to a different identifier.

    This function MUST NOT be modified. New normalization behavior goes
    in a new version function.
    """
    if not name:
        return ""
    decomposed = unicodedata.normalize("NFKD", name)
    no_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    cased = no_marks.casefold()
    no_punct = _PUNCTUATION_RE.sub("", cased)
    collapsed = _WHITESPACE_RE.sub(" ", no_punct)
    return collapsed.strip()


# Combining-diacritic Unicode blocks. normalize_name_v2 strips marks ONLY in
# these ranges — deliberately NOT via unicodedata.combining(). Two reasons
# (#1584):
#   1. Membership here is version-STABLE: every code point in these blocks was
#      assigned no later than Unicode 5.x, so the set does not change across the
#      supported Pythons (U14.0 .. U16.0). combining() instead returns 0 for a
#      mark assigned in a later Unicode, so it strips differently per runtime.
#   2. These blocks hold the accents NFKD produces for Latin/Greek/Cyrillic
#      precomposed letters (café -> cafe) but NOT the Indic/Arabic combining
#      marks that are letters in their own right (Devanagari virama U+094D,
#      anusvara U+0902; Arabic harakat U+064B–065F). combining() would drop
#      those too, merging क्ष with कष — a silent identity collision.
_V2_DIACRITIC_BLOCKS: tuple[tuple[int, int], ...] = (
    (0x0300, 0x036F),  # Combining Diacritical Marks
    (0x1AB0, 0x1AFF),  # Combining Diacritical Marks Extended
    (0x1DC0, 0x1DFF),  # Combining Diacritical Marks Supplement
    (0x20D0, 0x20FF),  # Combining Diacritical Marks for Symbols
    (0xFE20, 0xFE2F),  # Combining Half Marks
)


def _in_v2_diacritic_block(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _V2_DIACRITIC_BLOCKS)


def _v2_is_kept(ch: str) -> bool:
    """Keep letters, numbers, combining marks and underscore (and whitespace
    is handled separately); drop punctuation / symbols / separators.

    Keeping combining marks (category ``M*``) is what lets the Indic/Arabic
    marks survive the punctuation step — ``re``'s ``\\w`` (used by v1) does not
    match them, so v1 silently dropped them here even if they had been kept
    during mark-stripping.
    """
    if ch == "_":
        return True
    return unicodedata.category(ch)[0] in ("L", "N", "M")


def normalize_name_v2(name: str) -> str:
    """
    Normalize a human-readable name to a stable seed string (v2).

    Rules (v2, frozen once released):
    - NFKD decomposition
    - Drop combining marks ONLY in the stable diacritic blocks
      (:data:`_V2_DIACRITIC_BLOCKS`): strips Latin/Greek/Cyrillic accents
      (``café`` -> ``cafe``) but KEEPS Indic/Arabic marks that are letters in
      their own right, so ``क्ष`` and ``कष`` stay distinct
    - Casefold (lowercase; locale-independent)
    - Keep letters, numbers, combining marks and underscore; drop punctuation
      and symbols; collapse whitespace to a single space; strip ends

    This differs from v1 in two ways, both to stop v1's silent merging of
    distinct non-Latin names and to reduce v1's Unicode-version dependence to a
    rare, detectable residual (see NORMALIZER_VERSIONS / NORMALIZER_UNIDATA_VERSION
    and #1584). It is a NEW normalizer: it does not re-seed anything. Whether and
    how a consumer migrates existing v1 seeds to v2 is the consumer's decision
    (people-layer epic sm#3409), not this function's.

    Returns an empty string if input is ``None`` or empty after normalization.

    This function MUST NOT be modified once released. New behavior goes in a
    new version.
    """
    if not name:
        return ""
    decomposed = unicodedata.normalize("NFKD", name)
    no_marks = "".join(c for c in decomposed if not _in_v2_diacritic_block(c))
    cased = no_marks.casefold()
    kept = "".join(c for c in cased if _v2_is_kept(c) or c.isspace())
    collapsed = _WHITESPACE_RE.sub(" ", kept)
    return collapsed.strip()


def normalize_phone_v1(phone: str) -> str:
    """
    Normalize a phone number to a stable comparison key.

    Rules (v1, frozen):
    - Drop a trailing extension (``x12``, ``ext. 12``, ``extension 12``)
    - Keep ASCII digits only
    - Drop a leading US country code ``1`` when 11 digits remain
    - Return an empty string when fewer than 7 digits remain, so fragments
      are never treated as identity evidence

    ``"(512) 555-0100"``, ``"512-555-0100"``, ``"+1 512 555 0100"`` and
    ``"512-555-0100 x12"`` all become ``"5125550100"``. Numbers with another
    country code keep it.

    This function MUST NOT be modified. New behavior goes in a new version.
    """
    if not phone:
        return ""
    without_extension = _PHONE_EXTENSION_RE.sub("", str(phone))
    digits = _NON_DIGIT_RE.sub("", without_extension)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 7 else ""


def _fold_address_text(value: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", str(value).replace("#", " unit "))
    no_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    spaced = _ADDRESS_PUNCTUATION_RE.sub(" ", no_marks.casefold())
    return _WHITESPACE_RE.sub(" ", spaced).strip().split()


def normalize_address_v1(
    street: str, city: str = "", state: str = "", postal_code: str = "",
) -> str:
    """
    Normalize postal address components to a stable comparison key.

    Rules (v1, frozen). Each component is NFKD-decomposed with combining
    marks removed, casefolded, punctuation replaced with spaces and
    whitespace collapsed, then:

    - street: USPS Publication 28 street-suffix and directional
      abbreviations (``avenue`` -> ``ave``, ``north`` -> ``n``); unit
      designators (``#``, ``apt``, ``apartment``, ``suite``, ``ste``,
      ``unit``, ``room``, ``no``) all become ``unit``, and a designator
      followed by ``#`` counts once, so ``Apt #2`` matches ``Apt 2``
    - city: folded only
    - state: a US state name, ``District of Columbia`` or ``Puerto Rico``
      becomes its postal code (``Texas`` -> ``tx``, ``New York`` -> ``ny``);
      other values are folded
    - postal_code: the first five digits, left-padded with zeros so a ZIP
      stored as a number (``2134``) matches ``02134``; ZIP+4 keeps the ZIP

    Components are joined with ``" | "`` so a word cannot move between
    fields. Returns an empty string when the street is empty: city, state or
    ZIP alone is not an address. This is a comparison key, not a deliverable
    USPS address; it does not validate that the address exists.

    Known gaps in v1: territory names other than Puerto Rico (``Guam``,
    ``Virgin Islands``) and ``D.C.`` are folded but not mapped to their
    codes, so they do not match ``GU``, ``VI`` or ``DC``; and a non-US postal
    code keeps only its digits, so two different Canadian or UK codes can
    compare equal. Closing them needs a new version.

    This function MUST NOT be modified once released. New behavior goes in a
    new version.
    """
    street_tokens = [_STREET_ABBREVIATIONS.get(token, token) for token in _fold_address_text(street or "")]
    street_tokens = [
        token for position, token in enumerate(street_tokens)
        if not (token == "unit" and position and street_tokens[position - 1] == "unit")
    ]
    if not street_tokens:
        return ""
    state_text = " ".join(_fold_address_text(state or ""))
    zip_digits = _NON_DIGIT_RE.sub("", str(postal_code or ""))[:5]
    parts = [
        " ".join(street_tokens),
        " ".join(_fold_address_text(city or "")),
        _STATE_CODES.get(state_text, state_text),
        zip_digits.zfill(5) if zip_digits else "",
    ]
    return " | ".join(parts)
