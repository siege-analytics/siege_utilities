"""Identity and input-validation regressions for CRM deduplication (#1416)."""

import json
import logging

import pandas as pd
import pytest

from siege_utilities.connectors._dedup import CRM_NAMESPACE, crm_dedup_pipeline
from siege_utilities.identifiers.uuid_generation import uuid5_from_seed


OUTPUT_COLUMNS = [
    "canonical_id", "normalized_name", "source_system", "source_id",
    "match_confidence", "name_candidate_id",
]
LEGACY_NAME_ID = str(uuid5_from_seed(CRM_NAMESPACE, "maria garcia"))


def _contact(source_id, **overrides):
    return {
        "first_name": "Maria",
        "last_name": "Garcia",
        "source_system": "crm_a",
        "source_id": source_id,
        **overrides,
    }


@pytest.mark.parametrize(
    "missing", [["source_id"], ["source_system"], ["source_id", "source_system"]],
)
def test_missing_required_columns_skip_entire_frame(missing, caplog):
    invalid = pd.DataFrame([_contact("bad-1"), _contact("bad-2")]).drop(columns=missing)
    valid = pd.DataFrame([_contact("valid")])

    with caplog.at_level(logging.WARNING):
        result = crm_dedup_pipeline([invalid, valid])

    assert result["source_id"].tolist() == ["valid"]
    assert list(result.columns) == OUTPUT_COLUMNS
    assert "DataFrame 0 missing columns" in caplog.text
    assert "skipping" in caplog.text
    assert all(column in caplog.text for column in missing)


@pytest.mark.parametrize("separate_frames", [False, True])
def test_same_normalized_name_with_different_emails_stays_distinct(separate_frames):
    rows = [
        _contact("a", email="maria.a@example.com"),
        _contact("b", first_name=" MARIA ", last_name="GARCIA",
                 source_system="crm_b", email="maria.b@example.com"),
    ]
    frames = [pd.DataFrame([row]) for row in rows] if separate_frames else [pd.DataFrame(rows)]

    result = crm_dedup_pipeline(frames)

    assert len(result) == 2
    assert result["normalized_name"].nunique() == 1
    assert result["canonical_id"].nunique() == 2


def test_same_name_and_normalized_email_match_with_full_confidence():
    frames = [
        pd.DataFrame([_contact("a", email=" Maria@Example.COM ")]),
        pd.DataFrame([_contact("b", source_system="crm_b", email="maria@example.com")]),
        pd.DataFrame([_contact("name-only", source_system="crm_c")]),
    ]

    result = crm_dedup_pipeline(frames).set_index("source_id")

    assert result.loc["a", "canonical_id"] == result.loc["b", "canonical_id"]
    # An uncorroborated namesake must not join the identifier-backed match.
    assert result.loc["a", "canonical_id"] != result.loc["name-only", "canonical_id"]
    assert result.loc["name-only", "match_confidence"] == 0.5
    # Nothing conflicts with the name-only namesake, so the identified group
    # is a review candidate rather than a certain identity.
    assert result.loc[["a", "b"], "match_confidence"].eq(0.75).all()


def test_identified_group_without_unmerged_namesakes_keeps_full_confidence():
    frame = pd.DataFrame([
        _contact("a", email=" Maria@Example.COM "),
        _contact("b", source_system="crm_b", email="maria@example.com"),
    ])

    assert crm_dedup_pipeline([frame])["match_confidence"].eq(1.0).all()


def test_name_only_match_is_review_candidate_with_legacy_key():
    frames = [
        pd.DataFrame([_contact("a")]),
        pd.DataFrame([_contact("b", source_system="crm_b")]),
    ]

    result = crm_dedup_pipeline(frames)

    assert result["canonical_id"].nunique() == 2
    assert not result["canonical_id"].eq(LEGACY_NAME_ID).any()
    # Merge tables persisted by earlier versions join on the legacy key.
    assert result["name_candidate_id"].eq(LEGACY_NAME_ID).all()
    assert result["match_confidence"].eq(0.5).all()


def test_empty_and_no_name_rows_are_skipped():
    nameless = pd.DataFrame([
        _contact("empty", first_name="", last_name=""),
        _contact("whitespace", first_name=" \t", last_name=" "),
        _contact("punctuation", first_name="---", last_name="!!!"),
        _contact("none", first_name=None, last_name=None),
        _contact("nan", first_name=float("nan"), last_name=float("nan")),
        _contact("pd-na", first_name=pd.NA, last_name=pd.NA),
    ])
    missing_names = pd.DataFrame([{"source_system": "crm_a", "source_id": "missing"}])

    result = crm_dedup_pipeline([
        pd.DataFrame(), nameless, missing_names, pd.DataFrame([_contact("valid")]),
    ])

    assert result["source_id"].tolist() == ["valid"]
    assert result["normalized_name"].tolist() == ["maria garcia"]


@pytest.mark.parametrize("missing_name", [None, float("nan"), pd.NA])
def test_missing_name_part_is_not_converted_to_text(missing_name):
    frame = pd.DataFrame([_contact("a", first_name=missing_name)])

    result = crm_dedup_pipeline([frame])

    assert result["normalized_name"].tolist() == ["garcia"]
    assert result["match_confidence"].tolist() == [0.25]


@pytest.mark.parametrize("missing_identifier", [None, "", " \t", float("nan"), pd.NA])
def test_missing_identifier_value_falls_back_to_source_record_identity(missing_identifier):
    frame = pd.DataFrame([_contact("a", email=missing_identifier)])

    result = crm_dedup_pipeline([frame])

    record_seed = '["source_record", "crm_a", "a"]'
    assert result["canonical_id"].tolist() == [str(uuid5_from_seed(CRM_NAMESPACE, record_seed))]
    assert result["name_candidate_id"].tolist() == [LEGACY_NAME_ID]
    assert result["match_confidence"].tolist() == [0.5]


def test_custom_identifier_columns_replace_default_email():
    frame = pd.DataFrame([
        _contact("a", email="a@example.com", member_id=" MEMBER-1 "),
        _contact("b", email="b@example.com", member_id="member-1"),
        _contact("c", email="a@example.com", member_id="member-2"),
    ])

    result = crm_dedup_pipeline([frame], identifier_columns=["member_id"]).set_index("source_id")

    assert result.loc["a", "canonical_id"] == result.loc["b", "canonical_id"]
    assert result.loc["a", "canonical_id"] != result.loc["c", "canonical_id"]
    # Email is not a configured column here, so nothing conflicts and the two
    # same-name groups are review candidates.
    assert result["match_confidence"].eq(0.75).all()


def test_empty_identifier_columns_disables_identifier_merging():
    frame = pd.DataFrame([
        _contact("a", email="same@example.com"),
        _contact("b", email="same@example.com"),
    ])

    result = crm_dedup_pipeline([frame], identifier_columns=[])

    assert result["canonical_id"].nunique() == 2
    assert result["name_candidate_id"].eq(LEGACY_NAME_ID).all()
    assert result["match_confidence"].eq(0.5).all()


def test_multiple_identifiers_use_available_columns_and_unambiguous_values():
    frame = pd.DataFrame([
        _contact("a", email="a|b", member_id="c"),
        _contact("b", email="a", member_id="b|c"),
        _contact("c", email="a|b", member_id="different"),
    ])

    result = crm_dedup_pipeline([frame], identifier_columns=["absent", "email", "member_id"])
    reordered = crm_dedup_pipeline([frame], identifier_columns=["member_id", "email"])

    # a and c share the email "a|b" and link (member_id differs but only email
    # blocks); b's email "a" is not confused with "a|b" and conflicts, so b
    # stays apart at full confidence.
    by_id = result.set_index("source_id")["canonical_id"]
    assert by_id["a"] == by_id["c"]
    assert by_id["b"] != by_id["a"]
    assert result["match_confidence"].eq(1.0).all()
    pd.testing.assert_frame_equal(result, reordered)


def test_identifier_column_names_distinguish_equal_values():
    frames = [
        pd.DataFrame([_contact("a", member_id="123")]),
        pd.DataFrame([_contact("b", account_id="123")]),
    ]

    result = crm_dedup_pipeline(frames, identifier_columns=["member_id", "account_id"])

    assert result["canonical_id"].nunique() == 2


def test_custom_source_columns_are_required_and_preserved():
    frame = pd.DataFrame([_contact("a")]).rename(
        columns={"source_system": "crm", "source_id": "record_id"},
    )
    invalid = frame.drop(columns="record_id")

    result = crm_dedup_pipeline([invalid, frame], source_system_column="crm", source_id_column="record_id")

    assert result["record_id"].tolist() == ["a"]
    assert list(result.columns) == [
        "canonical_id", "normalized_name", "crm", "record_id", "match_confidence", "name_candidate_id",
    ]


@pytest.mark.parametrize("frames", [[], [pd.DataFrame()], [pd.DataFrame([_contact("a", first_name="", last_name="")])]])
def test_empty_input_keeps_return_columns(frames):
    result = crm_dedup_pipeline(frames)

    assert result.empty
    assert list(result.columns) == OUTPUT_COLUMNS


def test_all_invalid_frames_return_empty_schema():
    result = crm_dedup_pipeline([pd.DataFrame([{"first_name": "Maria", "last_name": "Garcia"}])])

    assert result.empty
    assert list(result.columns) == OUTPUT_COLUMNS


@pytest.mark.parametrize("identifier, confidence", [
    (" NaN ", 0.5),
    ("\tNoNe\t", 0.5),
    (" NULL ", 0.5),
    (" <nA> ", 0.5),
    (" nAt ", 0.5),
    ("member-nan-1", 1.0),
    ("member-none-1", 1.0),
    ("member-null-1", 1.0),
    ("member-<na>-1", 1.0),
    ("member-nat-1", 1.0),
])
def test_textual_null_filter_matches_only_whole_normalized_tokens(identifier, confidence):
    frame = pd.DataFrame([
        _contact("a", member_id=identifier),
        _contact("b", source_system="crm_b", member_id=identifier),
    ])

    result = crm_dedup_pipeline([frame], identifier_columns=["member_id"])

    assert result["match_confidence"].eq(confidence).all()
    # Textual nulls are not corroboration, so those namesakes stay unmerged.
    assert result["canonical_id"].nunique() == (2 if confidence == 0.5 else 1)
    assert result["name_candidate_id"].eq(LEGACY_NAME_ID).all()


def test_textual_null_does_not_change_a_valid_identifier_match():
    frame = pd.DataFrame([
        _contact("a", email=" None ", member_id="123"),
        _contact("b", source_system="crm_b", member_id="123"),
    ])

    result = crm_dedup_pipeline([frame], identifier_columns=["email", "member_id"])

    assert result["canonical_id"].nunique() == 1
    assert result["match_confidence"].eq(1.0).all()


@pytest.mark.parametrize("name_columns, confidence", [
    (["first_name", "last_name"], 0.25),
    (["first_name", "absent"], 0.25),
    (["first_name"], 0.5),
])
def test_name_only_confidence_uses_configured_name_parts(name_columns, confidence):
    frame = pd.DataFrame([_contact("a", last_name=" \t")])

    result = crm_dedup_pipeline([frame], name_columns=name_columns)

    assert result["normalized_name"].tolist() == ["maria"]
    assert result["match_confidence"].tolist() == [confidence]


@pytest.mark.parametrize("sentinel", ["nan", "NaN", "None", "null", "<NA>", "NaT"])
def test_textual_null_identifier_is_not_corroborating_evidence(sentinel):
    frame = pd.DataFrame([
        _contact("a", email=sentinel),
        _contact("b", source_system="crm_b", email=sentinel),
    ])
    result = crm_dedup_pipeline([frame])
    assert result["match_confidence"].lt(1.0).all()


def test_surname_only_rows_are_weaker_than_full_name_candidates():
    frame = pd.DataFrame([
        _contact("a", first_name=None),
        _contact("b", source_system="crm_b", first_name=float("nan")),
        _contact("c"),
        _contact("d", source_system="crm_b"),
    ])
    r = crm_dedup_pipeline([frame]).set_index("source_id")

    assert r["canonical_id"].nunique() == 4
    assert r.loc["a", "name_candidate_id"] == r.loc["b", "name_candidate_id"]
    assert r.loc["a", "match_confidence"] < r.loc["c", "match_confidence"]


@pytest.mark.parametrize("identifier_columns", [None, []])
def test_uncorroborated_namesakes_stay_distinct_final_entities(identifier_columns):
    frames = [
        pd.DataFrame([_contact("a")]),
        pd.DataFrame([_contact("b", source_system="crm_b")]),
    ]

    result = crm_dedup_pipeline(frames, identifier_columns=identifier_columns)
    groups = result.groupby("canonical_id")["source_id"].apply(sorted).tolist()

    # A consumer grouping by canonical_id must not coalesce the namesakes.
    assert sorted(groups) == [["a"], ["b"]]
    # The name match survives only as a review-only candidate key.
    assert result["name_candidate_id"].eq(LEGACY_NAME_ID).all()
    assert result["match_confidence"].eq(0.5).all()


@pytest.mark.parametrize("missing_key", [None, float("nan"), pd.NA, "", " \t"])
def test_uncorroborated_rows_with_missing_source_key_stay_distinct(missing_key):
    frame = pd.DataFrame([
        _contact(missing_key),
        _contact(missing_key),
        _contact("a", source_system=missing_key),
    ])

    result = crm_dedup_pipeline([frame])
    rerun = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 3
    assert result["name_candidate_id"].eq(LEGACY_NAME_ID).all()
    # Deterministic for identical input.
    assert sorted(result["canonical_id"]) == sorted(rerun["canonical_id"])


def test_missing_source_key_rows_with_duplicate_index_labels_stay_distinct():
    first = pd.DataFrame([_contact(None)])
    second = pd.DataFrame([_contact(None, first_name="John", last_name="Smith")])
    # concat without ignore_index repeats label 0.
    frame = pd.concat([first, second])

    result = crm_dedup_pipeline([frame])

    assert frame.index.tolist() == [0, 0]
    assert result["canonical_id"].nunique() == 2


def test_corroborated_match_and_uncorroborated_namesake_share_only_candidate_key():
    frame = pd.DataFrame([
        _contact("a", email="maria@example.com"),
        _contact("b", source_system="crm_b", email="maria@example.com"),
        _contact("c", source_system="crm_c"),
    ])

    r = crm_dedup_pipeline([frame]).set_index("source_id")

    assert r.loc["a", "canonical_id"] == r.loc["b", "canonical_id"]
    assert r.loc["c", "canonical_id"] != r.loc["a", "canonical_id"]
    assert r["name_candidate_id"].eq(LEGACY_NAME_ID).all()


def test_repeated_uncorroborated_source_record_keeps_one_identity():
    frames = [pd.DataFrame([_contact("a")]), pd.DataFrame([_contact("a")])]

    result = crm_dedup_pipeline(frames)

    assert result["canonical_id"].nunique() == 1


def test_log_reports_unmerged_review_candidate_groups(caplog):
    frame = pd.DataFrame([
        _contact("a"),
        _contact("b", source_system="crm_b"),
        _contact("c", first_name="Ana", email="ana@example.com"),
        _contact("d", first_name="Ana", source_system="crm_b", email="ana@example.com"),
        _contact("a"),
    ])

    with caplog.at_level(logging.INFO, logger="siege_utilities.connectors._dedup"):
        crm_dedup_pipeline([frame])

    # The repeated source row "a" is not an identifier-corroborated match.
    assert "5 records → 3 canonical IDs" in caplog.text
    assert "2 records in identifier-corroborated matches" in caplog.text
    assert "1 name candidate groups left unmerged for review" in caplog.text


# --- One corroborating key suffices, with name and conflict guards (#1416 B) ---


def _ids(frame, **kwargs):
    return crm_dedup_pipeline([frame], **kwargs).set_index("source_id")["canonical_id"]


def test_chain_by_email_then_phone_forms_one_identity():
    frame = pd.DataFrame([
        _contact("a", email="maria@example.com"),
        _contact("b", source_system="crm_b", email="maria@example.com", phone="512-555-0100"),
        _contact("c", source_system="crm_c", phone="(512) 555-0100"),
    ])

    ids = _ids(frame)

    assert ids.nunique() == 1


def test_one_shared_key_merges_records_with_different_identifier_sets():
    frame = pd.DataFrame([
        _contact("a", email="maria@example.com", phone="512-555-0100"),
        _contact("b", source_system="crm_b", email="maria@example.com"),
    ])

    # Explicit columns so the old all-keys-must-agree rule cannot pass this.
    assert _ids(frame, identifier_columns=["email", "phone"]).nunique() == 1


def test_different_names_sharing_a_household_email_stay_split():
    frame = pd.DataFrame([
        _contact("a", email="garcia.family@example.com"),
        _contact("b", first_name="Jose", source_system="crm_b", email="garcia.family@example.com"),
    ])

    assert _ids(frame).nunique() == 2


def test_namesakes_with_conflicting_emails_sharing_a_phone_stay_split(caplog):
    frame = pd.DataFrame([
        _contact("a", email="maria.a@example.com", phone="512-555-0100"),
        _contact("b", source_system="crm_b", email="maria.b@example.com", phone="512-555-0100"),
    ])

    with caplog.at_level(logging.WARNING, logger="siege_utilities.connectors._dedup"):
        result = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 2
    assert result["name_candidate_id"].nunique() == 1
    # Kept apart by an email conflict: probably different people, full confidence.
    assert result["match_confidence"].eq(1.0).all()
    assert "1 identifier links not merged because emails conflict" in caplog.text


def test_chain_through_an_email_conflict_is_cut():
    # a-b share a phone, b-c share an address, but a and c hold different emails.
    frame = pd.DataFrame([
        _contact("a", email="maria.a@example.com", phone="512-555-0100"),
        _contact("b", source_system="crm_b", phone="512-555-0100", address_street="9 Oak St",
                 address_city="Austin", address_state="TX"),
        _contact("c", source_system="crm_c", email="maria.c@example.com", address_street="9 Oak Street",
                 address_city="Austin", address_state="TX"),
    ])

    ids = _ids(frame)

    assert ids["a"] != ids["c"]
    # b links to both people, so it is evidence for neither and stays apart.
    assert ids["b"] not in {ids["a"], ids["c"]}
    assert ids.nunique() == 3


def test_record_linking_two_conflicting_groups_joins_neither():
    # b shares a phone with y and with a, whose emails conflict: the phone does
    # not say which person b is, so b joins neither, y and a stay apart, and
    # all three remain reviewable through name_candidate_id.
    frame = pd.DataFrame([
        _contact("y", email="maria.y@example.com", phone="512-555-0100"),
        _contact("a", source_system="crm_b", email="maria.a@example.com", phone="512-555-0100"),
        _contact("b", source_system="crm_c", phone="512-555-0100"),
    ])

    result = crm_dedup_pipeline([frame]).set_index("source_id")

    assert result.loc["y", "canonical_id"] != result.loc["a", "canonical_id"]
    assert result.loc["b", "canonical_id"] not in {result.loc["y", "canonical_id"], result.loc["a", "canonical_id"]}
    assert result["name_candidate_id"].nunique() == 1
    assert result.loc["b", "match_confidence"] == 0.75


@pytest.mark.parametrize("kwargs, message", [
    ({"identifier_normalizers": {"phone": "not callable"}}, "must be callable"),
    ({"address_columns": ["a", "b", "c", "d", "e"]}, "at most 4 columns"),
    ({"identifier_columns": ["email", "address"]}, "collides with the composite"),
])
def test_invalid_identifier_configuration_raises(kwargs, message):
    with pytest.raises(ValueError, match=message):
        crm_dedup_pipeline([pd.DataFrame([_contact("a")])], **kwargs)


def test_custom_normalizer_is_added_to_the_phone_default():
    frame = pd.DataFrame([
        _contact("a", phone="(512) 555-0100", member_id=" M-1 "),
        _contact("b", source_system="crm_b", phone="512.555.0100", member_id="m1"),
    ])

    ids = _ids(
        frame,
        identifier_columns=["phone", "member_id"],
        identifier_normalizers={"member_id": lambda v: v.replace("-", "").strip().lower()},
    )

    assert ids.nunique() == 1


@pytest.mark.parametrize("left, right", [
    ({"phone": "512-555-0100"}, {"phone": "512-555-0199"}),
    ({"address_street": "100 Main St"},
     {"address_street": "100 Main St", "address_city": "Austin", "address_state": "TX"}),
    ({"address_street": "1 Main St", "address_postal_code": "02134"},
     {"address_street": "1 Main St", "address_postal_code": 2134}),
    ({"address_street": "100 Main St #2"}, {"address_street": "100 Main St Apt 2"}),
    ({"phone": "512-555-0100", "address_street": "9 Oak St"},
     {"phone": "512-555-0199", "address_street": "100 Main St"}),
])
def test_equal_email_still_merges_when_phone_or_address_differ(left, right):
    # Every pair that merged at f71e3cd9 on an equal email must still merge:
    # phone and address link but never block.
    frame = pd.DataFrame([
        _contact("a", email="maria@example.com", **left),
        _contact("b", source_system="crm_b", email="maria@example.com", **right),
    ])

    result = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 1
    assert result["match_confidence"].eq(1.0).all()


def test_email_only_migration_setting_ignores_phone_and_address():
    frame = pd.DataFrame([
        _contact("a", phone="512-555-0100"),
        _contact("b", source_system="crm_b", phone="(512) 555-0100"),
    ])

    assert _ids(frame).nunique() == 1
    assert _ids(frame, identifier_columns=["email"], address_columns=[]).nunique() == 2


def test_unmerged_namesakes_without_email_conflict_are_review_candidates():
    # Only an email on one side and only an address on the other: no shared
    # identifier and no conflict, so they could be one person.
    frame = pd.DataFrame([
        _contact("a", email="grace@example.com"),
        _contact("b", source_system="crm_b", address_street="300 Elm St",
                 address_city="Dallas", address_state="TX", address_postal_code="75201"),
    ])

    result = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 2
    assert result["name_candidate_id"].nunique() == 1
    assert result["match_confidence"].eq(0.75).all()


def test_namesakes_sharing_nothing_stay_split():
    frame = pd.DataFrame([
        _contact("a", email="maria.a@example.com"),
        _contact("b", source_system="crm_b", phone="512-555-0100"),
    ])

    assert _ids(frame).nunique() == 2


def test_identities_do_not_depend_on_row_order():
    rows = [
        _contact("a", email="maria@example.com"),
        _contact("b", source_system="crm_b", email="maria@example.com", phone="512-555-0100"),
        _contact("c", source_system="crm_c", phone="512 555 0100"),
        _contact("d", first_name="Ana", email="ana@example.com"),
        _contact("e", first_name="Ana", source_system="crm_b"),
    ]

    forward = _ids(pd.DataFrame(rows))
    backward = _ids(pd.DataFrame(rows[::-1]))

    pd.testing.assert_series_equal(forward.sort_index(), backward.sort_index())


def test_unmerged_identifier_record_keeps_its_own_seed_id():
    frame = pd.DataFrame([_contact("a", email="maria@example.com")])
    seed = json.dumps(["maria garcia", {"email": "maria@example.com"}], sort_keys=True)

    assert _ids(frame)["a"] == str(uuid5_from_seed(CRM_NAMESPACE, seed))


# --- Normalized phone and address keys (#1416 A) ---


@pytest.mark.parametrize("phone", ["(512) 555-0100", "+1 512 555 0100"])
def test_phone_variants_corroborate_by_default(phone):
    frame = pd.DataFrame([
        _contact("a", phone="512-555-0100"),
        _contact("b", source_system="crm_b", phone=phone),
    ])

    result = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 1
    assert result["match_confidence"].eq(1.0).all()


def test_address_variants_corroborate_by_default():
    frame = pd.DataFrame([
        _contact("a", address_street="100 Congress Avenue", address_city="Austin",
                 address_state="Texas", address_postal_code="78701-1234"),
        _contact("b", source_system="crm_b", address_street="100 congress ave.",
                 address_city="AUSTIN", address_state="TX", address_postal_code="78701"),
    ])

    assert _ids(frame).nunique() == 1


def test_distinct_addresses_do_not_corroborate():
    frame = pd.DataFrame([
        _contact("a", address_street="100 N Main St", address_city="Austin", address_state="TX"),
        _contact("b", source_system="crm_b", address_street="100 S Main St", address_city="Austin",
                 address_state="TX"),
    ])

    assert _ids(frame).nunique() == 2


def test_address_without_street_is_not_identity_evidence():
    frame = pd.DataFrame([
        _contact("a", address_city="Austin", address_state="TX", address_postal_code="78701"),
        _contact("b", source_system="crm_b", address_city="Austin", address_state="TX",
                 address_postal_code="78701"),
    ])

    result = crm_dedup_pipeline([frame])

    assert result["canonical_id"].nunique() == 2
    assert result["match_confidence"].eq(0.5).all()


def test_empty_identifier_and_address_columns_disable_identifier_merging():
    frame = pd.DataFrame([
        _contact("a", email="maria@example.com", address_street="100 Congress Ave"),
        _contact("b", source_system="crm_b", email="maria@example.com", address_street="100 Congress Ave"),
    ])

    assert _ids(frame, identifier_columns=[], address_columns=[]).nunique() == 2


# --- #2033 items 3 & 4: pin the intended ID behaviour for edge cases --------


def test_name_only_record_with_null_source_id_uses_a_position_seed(caplog):
    """A name-only record (no corroborating identifier) is seeded from its
    source record; when either source column is null the seed falls back to
    the frame/row position, so its canonical_id differs from the
    present-source-key form. Intended fallback (#2033 item 3)."""
    present = crm_dedup_pipeline([pd.DataFrame([_contact("1")])])
    null_id = crm_dedup_pipeline([pd.DataFrame([_contact(None)])])
    present_cid = present["canonical_id"].iloc[0]
    null_cid = null_id["canonical_id"].iloc[0]
    # Null source_id -> a different, position-based canonical_id.
    assert present_cid != null_cid
    assert present_cid == str(uuid5_from_seed(CRM_NAMESPACE,
                                              json.dumps(["source_record", "crm_a", "1"])))
    assert null_cid == str(uuid5_from_seed(CRM_NAMESPACE,
                                           json.dumps(["unidentified_record", 0, 0])))


def test_two_null_key_namesakes_stay_distinct_by_position():
    """Two name-only records with null source keys must not collapse into one
    entity: the position seed keeps namesakes distinct (#2033 item 3)."""
    df = pd.DataFrame([_contact(None), _contact(None)])
    result = crm_dedup_pipeline([df])
    assert result["canonical_id"].nunique() == 2


def test_nan_first_name_is_ignored_not_stringified():
    """A NaN name part is dropped, not rendered as the literal string 'nan':
    the normalized name and name_candidate_id come from the present parts only
    (#2033 item 4; the 6.0.0 ID that stringified NaN is not reproduced)."""
    nan_first = crm_dedup_pipeline([pd.DataFrame([_contact("1", first_name=float("nan"))])])
    assert nan_first["normalized_name"].iloc[0] == "garcia"
    assert "nan" not in nan_first["normalized_name"].iloc[0]
    assert nan_first["name_candidate_id"].iloc[0] == str(uuid5_from_seed(CRM_NAMESPACE, "garcia"))
    # Surname-only is a weaker name candidate.
    assert nan_first["match_confidence"].iloc[0] == 0.25


# --- #2033 item 2: bounded first pass is grouping-equivalent to all-pairs ----

from siege_utilities.connectors import _dedup as _D  # noqa: E402


def _reference_group_corroborated(records):
    """All-pairs oracle: the pre-#2033 first pass (compare every pair in a key
    group), with the unchanged second pass. The production _group_corroborated
    must produce the same partition and group emails as this (#2033 item 2)."""
    parent, emails, members_by_key = {}, {}, {}
    for index, record in enumerate(records):
        if not record["identifiers"]:
            continue
        parent[index] = index
        emails[index] = dict(record["emails"])
        for column, value in record["identifiers"].items():
            members_by_key.setdefault((record["normalized"], column, value), []).append(index)
    has_email = {index: bool(records[index]["emails"]) for index in parent}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(root, other):
        parent[other] = root
        for c, v in emails[other].items():
            emails[root].setdefault(c, v)

    for key in sorted(members_by_key):
        members = sorted(members_by_key[key], key=lambda i: records[i]["order_key"])
        for position, member in enumerate(members[1:], start=1):
            for earlier in members[:position]:
                if has_email[earlier] != has_email[member]:
                    continue
                root, other = find(earlier), find(member)
                if root == other or _D._conflicts(emails[root], emails[other]):
                    continue
                union(root, other)
    touched = {}
    for members in members_by_key.values():
        we = [i for i in members if has_email[i]]
        for i in members:
            if not has_email[i]:
                touched.setdefault(find(i), set()).update(we)
    ck = {}
    for i in parent:
        if not has_email[i]:
            root, key = find(i), records[i]["order_key"]
            ck[root] = min(ck.get(root, key), key)
    for lr in sorted(touched, key=lambda root: ck[root]):
        targets = sorted({find(i) for i in touched[lr]}, key=lambda root: records[root]["order_key"])
        if not targets:
            continue
        if any(_D._conflicts(emails[a], emails[b]) for p, a in enumerate(targets) for b in targets[p + 1:]):
            continue
        anchor = targets[0]
        for t in targets[1:]:
            union(find(anchor), find(t))
        union(find(anchor), find(lr))
    ss = {}
    for i in parent:
        root, seed = find(i), records[i]["seed"]
        ss[root] = min(ss.get(root, seed), seed)
    return ({i: ss[find(i)] for i in parent}, {i: emails[find(i)] for i in parent})


def _partition(group_seed):
    groups = {}
    for idx, gs in group_seed.items():
        groups.setdefault(gs, set()).add(idx)
    return frozenset(frozenset(v) for v in groups.values())


def _random_records(n, rng):
    names, emails_v, phones, addrs = (
        ["ada", "grace", "lin"], ["", "a@x", "b@x", "c@x"], ["", "p1", "p2"], ["", "d1", "d2"])
    recs = []
    for i in range(n):
        em, ph, ad = rng.choice(emails_v), rng.choice(phones), rng.choice(addrs)
        idents = {}
        if em:
            idents["email"] = em
        if ph:
            idents["phone"] = ph
        if ad:
            idents["address"] = ad
        recs.append({
            "normalized": rng.choice(names), "identifiers": idents,
            "emails": {"email": em} if em else {},
            "seed": f"s{i}", "order_key": (f"s{i}",),
            "source_system": "x", "source_id": str(i), "match_confidence": 1.0,
        })
    return recs


def test_bounded_first_pass_matches_all_pairs_reference_on_fuzz():
    """The O(k) bounded first pass must yield the same partition and group emails
    as the O(k^2) all-pairs oracle (one conflicting member can't block two
    compatible ones; a member can bridge two components). A regression that
    breaks the refusal/bridging semantics diverges here -> RED (#2033 item 2)."""
    import random
    rng = random.Random(20261224)
    for _ in range(3000):
        recs = _random_records(rng.randint(0, 8), rng)
        gs_prod, ge_prod, _ = _D._group_corroborated([dict(r) for r in recs])
        gs_ref, ge_ref = _reference_group_corroborated([dict(r) for r in recs])
        assert _partition(gs_prod) == _partition(gs_ref)
        assert {k: dict(v) for k, v in ge_prod.items()} == {k: dict(v) for k, v in ge_ref.items()}


def _rec(i, name, *, email=None, phone=None, address=None):
    idents = {}
    if email:
        idents["email"] = email
    if phone:
        idents["phone"] = phone
    if address:
        idents["address"] = address
    return {
        "normalized": name, "identifiers": idents,
        "emails": {"email": email} if email else {},
        "seed": f"s{i}", "order_key": (f"s{i}",),
        "source_system": "x", "source_id": str(i), "match_confidence": 1.0,
    }


# The named adversarial shapes from the #2033 item-2 review, asserted EXPLICITLY
# (not just left to the seeded fuzz) so the equivalence guard covers them by
# construction. Each must group identically under bounded and all-pairs.
_ADVERSARIAL_SHAPES = {
    "singletons": [_rec(0, "ada", email="a@x"), _rec(1, "lin", email="b@x")],
    "all-compatible": [_rec(0, "ada", email="a@x"), _rec(1, "ada", email="a@x"),
                       _rec(2, "ada", email="a@x")],
    "all-conflict": [_rec(0, "ada", phone="p1", email="a@x"),
                     _rec(1, "ada", phone="p1", email="b@x"),
                     _rec(2, "ada", phone="p1", email="c@x")],
    "bridging": [_rec(0, "ada", email="a@x"), _rec(1, "ada", email="a@x", phone="p1"),
                 _rec(2, "ada", phone="p1")],
    "one-conflicting-vs-two-compatible": [
        _rec(0, "ada", phone="p1", email="x@x"), _rec(1, "ada", phone="p1", email="x@x"),
        _rec(2, "ada", phone="p1", email="y@y")],
}


@pytest.mark.parametrize("shape", sorted(_ADVERSARIAL_SHAPES))
def test_bounded_matches_reference_on_adversarial_shapes(shape):
    """The bounded first pass matches the all-pairs oracle on each named #2033
    item-2 shape, including 'one conflicting member vs two compatible' and a
    member bridging two groups."""
    recs = _ADVERSARIAL_SHAPES[shape]
    gs_prod, ge_prod, _ = _D._group_corroborated([dict(r) for r in recs])
    gs_ref, ge_ref = _reference_group_corroborated([dict(r) for r in recs])
    assert _partition(gs_prod) == _partition(gs_ref)
    assert {k: dict(v) for k, v in ge_prod.items()} == {k: dict(v) for k, v in ge_ref.items()}


def test_one_conflicting_member_does_not_block_two_compatible():
    """Direct assertion of the invariant (not just prod==ref): two compatible
    members merge and the conflicting third stays separate. Reverting the
    conflict refusal reds this (the third wrongly joins)."""
    recs = _ADVERSARIAL_SHAPES["one-conflicting-vs-two-compatible"]
    gs, _, _ = _D._group_corroborated([dict(r) for r in recs])
    # indices 0 and 1 (compatible, share email x@x) merge; index 2 (y@y) separate.
    assert gs[0] == gs[1]
    assert gs[2] != gs[0]
