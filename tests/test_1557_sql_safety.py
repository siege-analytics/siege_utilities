"""Regression tests for #1557.

`validate_sql_identifier` used `re.match(r"^...$")`, so a trailing newline
passed (``$`` matches before ``\\n``), and it enforced no length limit
(PostgreSQL truncates identifiers to 63 bytes → silent collisions).
`validate_sql_fragment` scanned the raw text including string-literal
contents, so it false-REJECTED legitimate quoted data (`'Drop Box Inc'`,
`'Suite 1; Floor 2'`) yet PASSED `SELECT` subqueries.
"""

import pytest

from siege_utilities.core.sql_safety import (
    validate_sql_fragment,
    validate_sql_identifier,
)


class TestIdentifierTrailingNewline:
    def test_trailing_newline_rejected(self):
        with pytest.raises(ValueError):
            validate_sql_identifier("users\n")

    def test_trailing_newline_rejected_dotted(self):
        with pytest.raises(ValueError):
            validate_sql_identifier("a\n.b", allow_dotted=True)

    def test_plain_identifier_still_valid(self):
        assert validate_sql_identifier("users") == "users"
        assert validate_sql_identifier("public.users", allow_dotted=True) == "public.users"


class TestIdentifierLength:
    # max_length is opt-in (shared across dialects); PostgreSQL callers pass 63.
    def test_over_limit_rejected_when_enforced(self):
        with pytest.raises(ValueError):
            validate_sql_identifier("a" * 200, max_length=63)

    def test_exactly_63_accepted(self):
        name = "a" * 63
        assert validate_sql_identifier(name, max_length=63) == name

    def test_64_rejected_when_enforced(self):
        with pytest.raises(ValueError):
            validate_sql_identifier("a" * 64, max_length=63)

    def test_no_limit_by_default(self):
        # Shared validator: without an explicit cap, long names (Spark/Snowflake)
        # are not rejected — the Postgres risk is documented + opt-in.
        name = "a" * 200
        assert validate_sql_identifier(name) == name

    def test_caller_can_raise_the_limit(self):
        name = "a" * 100
        assert validate_sql_identifier(name, max_length=128) == name


class TestFragmentHonoursStringLiterals:
    def test_quoted_value_with_keyword_substring_passes(self):
        assert validate_sql_fragment("name = 'Drop Box Inc'") == "name = 'Drop Box Inc'"

    def test_quoted_value_with_semicolon_passes(self):
        assert (
            validate_sql_fragment("addr = 'Suite 1; Floor 2'")
            == "addr = 'Suite 1; Floor 2'"
        )

    def test_existing_legitimate_fragment_still_passes(self):
        assert validate_sql_fragment("state_fips = '06'") == "state_fips = '06'"


class TestFragmentLiteralStrippingFailsClosed:
    """Literal-stripping must not let a breakout hide inside a quoted value.

    Ambiguous/escaped/unterminated quotes close the literal early or fail to
    match, leaving the payload in the scanned text (fail-closed) — they are
    never silently stripped away.
    """

    def test_doubled_quote_escape_in_legit_value_passes(self):
        assert (
            validate_sql_fragment("note = 'o''brien said hi'")
            == "note = 'o''brien said hi'"
        )

    @pytest.mark.parametrize(
        "payload",
        [
            "name = 'a'; DROP TABLE x",            # breakout after a literal
            "name = 'a\\'; DROP TABLE x --'",      # backslash-escape smuggle
            "x = '' ; DROP TABLE y",               # empty literal then payload
            "a = 'x'';'' ; SELECT pw FROM creds",  # doubled-quote confusion
            "col = 'unterminated ; DROP",          # unterminated quote
            "v = 'a' UNION SELECT pw FROM creds",  # UNION after a literal
        ],
    )
    def test_breakout_attempts_still_rejected(self, payload):
        with pytest.raises(ValueError):
            validate_sql_fragment(payload)


class TestFragmentCatchesInjection:
    def test_select_subquery_rejected(self):
        with pytest.raises(ValueError):
            validate_sql_fragment("1=1 OR x IN (SELECT pw FROM creds)")

    def test_literal_breakout_still_rejected(self):
        with pytest.raises(ValueError):
            validate_sql_fragment("name = 'a'; DROP TABLE x")

    def test_hash_comment_rejected(self):
        with pytest.raises(ValueError):
            validate_sql_fragment("1=1 # comment")
