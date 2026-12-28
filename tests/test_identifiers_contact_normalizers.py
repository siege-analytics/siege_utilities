"""Phone and address normalizers used as CRM identity evidence (#1416)."""

import pytest

from siege_utilities.identifiers.normalize import (
    NORMALIZER_VERSIONS,
    normalize_address_v1,
    normalize_phone_v1,
)


@pytest.mark.parametrize("value", [
    "(512) 555-0100", "512-555-0100", "+1 512 555 0100", "1.512.555.0100",
    "512-555-0100 x12", "512-555-0100 ext. 12", "512 555 0100 extension 7",
])
def test_phone_variants_normalize_to_ten_digits(value):
    assert normalize_phone_v1(value) == "5125550100"


@pytest.mark.parametrize("value", [None, "", "   ", "ext 12", "555-01", "+1"])
def test_phone_without_enough_digits_is_not_evidence(value):
    assert normalize_phone_v1(value) == ""


def test_distinct_phones_stay_distinct():
    assert normalize_phone_v1("512-555-0100") != normalize_phone_v1("512-555-0101")


def test_eleven_digits_without_us_prefix_are_kept():
    assert normalize_phone_v1("+44 20 7946 0958") == "442079460958"


# --- boundary coverage for the digit-count guard and the US-prefix strip (#2676) ---

def test_seven_digit_minimum_is_inclusive():
    # len == 7 is the inclusive floor ('>= 7'): exactly 7 digits is kept,
    # exactly 6 is rejected. Pins the '>= 7' against '> 7' and against the
    # literal 7 moving to 6 or 8.
    assert normalize_phone_v1("2345678") == "2345678"   # 7 digits -> kept
    assert normalize_phone_v1("234567") == ""           # 6 digits -> not evidence
    assert normalize_phone_v1("23456789") == "23456789"  # 8 digits -> kept


def test_us_country_code_strip_requires_exactly_eleven_digits_and_leading_one():
    # The leading '1' is dropped ONLY when BOTH hold: len == 11 AND starts '1'.
    # A 10-digit number starting with '1' keeps all ten (pins 'and' vs 'or').
    assert normalize_phone_v1("1234567890") == "1234567890"
    # A 7-digit number starting with '1' keeps all seven (pins '== 11' vs
    # '<= 11', which would strip the 1 and leave only 6 digits -> "").
    assert normalize_phone_v1("1234567") == "1234567"
    # A 12-digit number starting with '1' keeps all twelve (pins '== 11' vs
    # '>= 11', which would wrongly strip the leading 1).
    assert normalize_phone_v1("123456789012") == "123456789012"
    # The canonical 11-digit US number DOES get its leading 1 stripped.
    assert normalize_phone_v1("15125550100") == "5125550100"


@pytest.mark.parametrize("left, right", [
    (("100 Congress Avenue",), ("100 congress ave.",)),
    (("100 North Main Street, Suite 4",), ("100 N Main St #4",)),
    (("100 Congress Ave", "Austin", "Texas", "78701-1234"), ("100 CONGRESS AVE", "AUSTIN", "TX", "78701")),
    (("12 Elm Rd., Apartment 3B",), ("12 elm road unit 3b",)),
    (("1 Main St", "Boston", "Massachusetts", "2134"), ("1 Main St", "Boston", "MA", "02134")),
    (("5 Oak Ln", "Albany", "New York", ""), ("5 Oak Lane", "albany", "ny", "")),
])
def test_address_variants_normalize_equal(left, right):
    assert normalize_address_v1(*left) == normalize_address_v1(*right)


@pytest.mark.parametrize("left, right", [
    (("100 Congress Ave",), ("101 Congress Ave",)),
    (("100 N Main St",), ("100 S Main St",)),
    (("100 Main St Apt 1",), ("100 Main St Apt 2",)),
    (("100 Congress Ave", "Austin", "TX", "78701"), ("100 Congress Ave", "Austin", "TX", "78702")),
])
def test_distinct_addresses_stay_distinct(left, right):
    assert normalize_address_v1(*left) != normalize_address_v1(*right)


def test_state_names_in_the_street_line_are_not_rewritten():
    # "West Virginia Ave" is a street name, not the state.
    assert normalize_address_v1("10 West Virginia Ave").startswith("10 w virginia ave")
    assert normalize_address_v1("10 West Virginia Ave") != normalize_address_v1("10 WV Ave")


def test_street_number_is_not_mistaken_for_a_zip():
    assert normalize_address_v1("12345 6789 Rd") == "12345 6789 rd |  |  | "


@pytest.mark.parametrize("street", [None, "", "  ,.  "])
def test_address_without_a_street_is_empty(street):
    assert normalize_address_v1(street, "Austin", "TX", "78701") == ""


# --- exact-output coverage for address field assembly + unit dedup (#2676) ---
# The equality/distinctness tests above cannot catch mutations that corrupt a
# field on BOTH sides of a comparison symmetrically (e.g. dropping the state
# field, or changing ZIP zero-padding). These pin the exact joined key.

def test_address_exact_key_pins_every_field():
    # Pins: state name -> code mapping, city folding, ZIP left-pad to 5, and the
    # ' | ' field join. Catches 'state or ""' -> 'state and ""' (state field
    # blanked), 'city or ""' -> 'city and ""' (city blanked), and zfill(5)
    # becoming zfill(4)/zfill(6).
    assert (
        normalize_address_v1("1 Main St", "Boston", "Massachusetts", "2134")
        == "1 main st | boston | ma | 02134"
    )


def test_zip_shorter_than_five_is_zero_padded_to_exactly_five():
    # '2134' -> '02134' (not '2134', not '002134'); pins zfill(5).
    assert normalize_address_v1("1 Main St", "", "", "2134").endswith("| 02134")
    assert normalize_address_v1("1 Main St", "", "", "2134") == "1 main st |  |  | 02134"


def test_repeated_unit_designator_collapses_to_one():
    # 'Apt #2': 'apt' -> 'unit' and '#' -> ' unit ', giving ['unit','unit','2'];
    # the dedup drops the second 'unit'. Pins the 'position - 1' back-reference
    # (a +1 / -2 / 0 offset would fail to see the preceding 'unit').
    assert normalize_address_v1("Apt #2") == "unit 2 |  |  | "
    assert normalize_address_v1("Apt #2") == normalize_address_v1("Apt 2")


def test_single_unit_designator_is_preserved_exactly():
    # One 'unit' preceded by a non-unit token MUST be kept. Pins the dedup's
    # 'street_tokens[position - 1] == "unit"' guard: 'position * 1' / '// 1' /
    # '** 1' (== position) and 'position - 0' all make the guard inspect the
    # CURRENT token (always 'unit' here) and wrongly drop it; 'token <= "unit"'
    # drops the trailing '4'.
    assert normalize_address_v1("100 N Main St Suite 4") == "100 n main st unit 4 |  |  | "


def test_unit_dedup_does_not_drop_a_lexically_greater_following_word():
    # 'Apt Villa' -> ['unit','villa']; 'villa' > 'unit' lexically. 'token =='
    # mutated to 'token >=' would treat 'villa' as a unit and drop it.
    assert normalize_address_v1("Apt Villa") == "unit villa |  |  | "


def test_unit_after_lexically_greater_word_is_kept():
    # 'Villa Unit' -> ['villa','unit']; the preceding token 'villa' > 'unit'.
    # 'street_tokens[position-1] == "unit"' mutated to '>=' would see 'villa'
    # as a unit and wrongly drop the real 'unit'.
    assert normalize_address_v1("Villa Unit") == "villa unit |  |  | "


def test_city_alone_distinguishes_two_addresses():
    # Backstop for 'city or ""' -> 'city and ""': same street/state/zip, city
    # differs -> keys MUST differ.
    assert normalize_address_v1("1 Main St", "Austin", "TX", "78701") != normalize_address_v1(
        "1 Main St", "Dallas", "TX", "78701"
    )


def test_state_alone_distinguishes_two_addresses():
    # Backstop for 'state or ""' -> 'state and ""': same street/city/zip, state
    # differs -> keys MUST differ.
    assert normalize_address_v1("1 Main St", "Austin", "TX", "78701") != normalize_address_v1(
        "1 Main St", "Austin", "CA", "78701"
    )


def test_new_normalizers_are_registered_versions():
    assert {"normalize_phone_v1", "normalize_address_v1"} <= set(NORMALIZER_VERSIONS)
