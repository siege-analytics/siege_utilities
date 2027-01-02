"""Mutation-hardening tests for config/models/credential.py (#2677, part of #2655).

These pin the Credential / OnePasswordCredential field-size constraints,
validators, and the (non-secret-leaking) accessor methods so that mutating a
bound, a comparison, or a guard is caught. A credential model whose length
caps or format validators silently weaken is a security regression: oversized
secrets, empty identifiers, or mis-classified sensitivity all pass.

Field size limits are enforced by pydantic FROM the Field(...) definition, so
a NumberReplacer mutant (e.g. max_length 500 -> 499/501) only dies if a test
exercises BOTH boundary sides: a value of exactly N must be ACCEPTED (kills the
N-1 mutant) and a value of N+1 must be REJECTED (kills the N+1 mutant).
"""

import pytest
import pydantic

pytestmark = pytest.mark.config

from siege_utilities.config.models.credential import (
    Credential, CredentialType, CredentialStatus, OnePasswordCredential,
)


def make_cred(**kw) -> Credential:
    base = dict(name="svc-cred", credential_type=CredentialType.API_KEY, service="github")
    base.update(kw)
    return Credential(**base)


def make_1p(**kw) -> OnePasswordCredential:
    base = dict(vault_id="Private", item_id="abc123", title="GH token",
                credential_name="github", service="github")
    base.update(kw)
    return OnePasswordCredential(**base)


# ---------------------------------------------------------------------------
# Credential field length boundaries (both sides of each cap)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,maxlen,needs_min8", [
    ("username", 100, False),
    ("password", 500, True),   # validate_password requires >= 8
    ("api_key", 500, True),    # validate_api_key requires >= 10 (so >=10 chars here)
    ("token", 1000, False),
    ("secret", 500, False),
    ("notes", 1000, False),
])
def test_credential_optional_field_max_length_boundary(field, maxlen, needs_min8):
    # exactly max_length is accepted...
    ok = make_cred(**{field: "a" * maxlen})
    val = getattr(ok, field)
    got = val.get_secret_value() if hasattr(val, "get_secret_value") else val
    assert len(got) == maxlen
    # ...one over max_length is rejected
    with pytest.raises(pydantic.ValidationError):
        make_cred(**{field: "a" * (maxlen + 1)})


def test_credential_name_max_length_boundary():
    assert make_cred(name="a" * 100).name == "a" * 100
    with pytest.raises(pydantic.ValidationError):
        make_cred(name="a" * 101)


def test_credential_service_max_length_boundary():
    assert make_cred(service="a" * 50).service == "a" * 50
    with pytest.raises(pydantic.ValidationError):
        make_cred(service="a" * 51)


def test_credential_service_one_char_accepted():
    # kills service min_length 1->2 (a single valid char must be accepted).
    assert make_cred(service="a").service == "a"


def test_credential_name_empty_rejected():
    # min_length=1 AND the validate_name regex both reject empty.
    with pytest.raises(pydantic.ValidationError):
        make_cred(name="")


def test_credential_error_does_not_echo_rejected_nonsecret_input():
    # hide_input_in_errors=True must suppress the offending value in str(err);
    # kills L204 True->False (a rejected field value must not appear in the error text).
    bad = "bad name WITH spaces!"
    try:
        make_cred(name=bad)
    except pydantic.ValidationError as e:
        assert bad not in str(e)
    else:
        pytest.fail("expected ValidationError")


def test_credential_service_empty_rejected():
    with pytest.raises(pydantic.ValidationError):
        make_cred(service="")


# ---------------------------------------------------------------------------
# Credential validators (regex + strength) — inversion / boundary
# ---------------------------------------------------------------------------

def test_credential_name_rejects_non_alnum():
    with pytest.raises(pydantic.ValidationError):
        make_cred(name="bad name!")  # space + '!' violate ^[A-Za-z0-9_-]+$


def test_credential_service_rejects_non_alnum():
    with pytest.raises(pydantic.ValidationError):
        make_cred(service="bad/service")


def test_credential_password_min_8_boundary():
    # 8 chars accepted, 7 rejected (validate_password: len < 8 raises)
    assert make_cred(password="a" * 8).password.get_secret_value() == "a" * 8
    with pytest.raises(pydantic.ValidationError):
        make_cred(password="a" * 7)


def test_credential_api_key_min_10_boundary():
    # exactly 10 accepted (len < 10 raises), 9 rejected.  Kills `< 10` -> `<= 10` / `< 11`.
    assert make_cred(api_key="a" * 10).api_key.get_secret_value() == "a" * 10
    with pytest.raises(pydantic.ValidationError):
        make_cred(api_key="a" * 9)


# ---------------------------------------------------------------------------
# is_valid / status comparison (kills Eq->LtE; Eq->Is is enum-equivalent)
# ---------------------------------------------------------------------------

def test_is_valid_true_only_for_active_status():
    assert make_cred(status=CredentialStatus.ACTIVE).is_valid() is True
    for st in (CredentialStatus.EXPIRED, CredentialStatus.REVOKED, CredentialStatus.PENDING):
        assert make_cred(status=st).is_valid() is False


def test_hide_input_in_errors_does_not_echo_bad_secret():
    # hide_input_in_errors=True in model_config; a rejected password must not
    # echo its plaintext in the error's string form.
    secret = "shortpw-SEKRET-7"[:7]  # 7 chars -> rejected by validate_password
    try:
        make_cred(password=secret)
    except pydantic.ValidationError as e:
        assert secret not in str(e)
    else:
        pytest.fail("expected ValidationError for short password")


# ---------------------------------------------------------------------------
# get_credential_data (AddNot on the expires_at/last_used guards)
# ---------------------------------------------------------------------------

def test_get_credential_data_expires_and_last_used_none():
    data = make_cred().get_credential_data()
    assert data["expires_at"] is None
    assert data["last_used"] is None


def test_get_credential_data_expires_and_last_used_set():
    from datetime import datetime, timezone
    ts = datetime(2027, 1, 1, tzinfo=timezone.utc)
    c = make_cred(expires_at=ts, last_used=ts)
    data = c.get_credential_data()
    assert data["expires_at"] == ts.isoformat()
    assert data["last_used"] == ts.isoformat()


# ---------------------------------------------------------------------------
# get_connection_info (AddNot guards + has_* True->False)
# ---------------------------------------------------------------------------

def test_get_connection_info_includes_present_fields():
    c = make_cred(username="u", api_key="a" * 10, token="t" * 10, secret="s" * 10)
    info = c.get_connection_info()
    assert info["username"] == "u"
    assert info["has_api_key"] is True
    assert info["has_token"] is True
    assert info["has_secret"] is True


def test_get_connection_info_omits_absent_fields():
    info = make_cred().get_connection_info()
    assert "username" not in info
    assert "has_api_key" not in info
    assert "has_token" not in info
    assert "has_secret" not in info


# ---------------------------------------------------------------------------
# OnePasswordCredential field boundaries + validator + config
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,minlen,maxlen,regex", [
    ("vault_id", 1, 50, True),
    ("item_id", 1, 50, True),
    ("title", 1, 100, False),
    ("credential_name", 1, 100, False),
    ("service", 1, 50, False),
])
def test_1p_field_length_boundaries(field, minlen, maxlen, regex):
    assert getattr(make_1p(**{field: "a" * maxlen}), field) == "a" * maxlen
    with pytest.raises(pydantic.ValidationError):
        make_1p(**{field: "a" * (maxlen + 1)})
    # title/credential_name/service have no regex validator, so min_length is the
    # ONLY empty guard -> a length-0 value must be rejected (kills min_length 1->0).
    with pytest.raises(pydantic.ValidationError):
        make_1p(**{field: ""})


@pytest.mark.parametrize("field", ["vault_id", "item_id", "title", "credential_name", "service"])
def test_1p_one_char_value_accepted(field):
    # kills min_length 1->2 on each 1P field (a single valid char must be accepted).
    assert getattr(make_1p(**{field: "a"}), field) == "a"


def test_1p_validate_id_rejects_bad_chars():
    # validate_1password_id regex; kills Delete_Not / double-not inversion on line 260.
    with pytest.raises(pydantic.ValidationError):
        make_1p(vault_id="bad id!")
    with pytest.raises(pydantic.ValidationError):
        make_1p(item_id="has/slash")


def test_1p_valid_ids_accepted():
    ref = make_1p(vault_id="V_1-a", item_id="I_2-b")
    assert ref.vault_id == "V_1-a" and ref.item_id == "I_2-b"


def test_1p_reference_string():
    assert make_1p().get_1password_reference() == "op://Private/abc123/github"


def test_1p_auto_sync_default_true():
    assert make_1p().auto_sync is True


def test_1p_validate_assignment_revalidates():
    # validate_assignment=True; assigning an invalid vault_id must re-validate and raise.
    op = make_1p()
    with pytest.raises(pydantic.ValidationError):
        op.vault_id = "bad id!"
