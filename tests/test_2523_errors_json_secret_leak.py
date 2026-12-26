"""#2523 - plaintext secrets must not leak via ValidationError.errors()/.json().

``hide_input_in_errors`` only scrubs ``str()``/``repr()`` of a
``ValidationError``; ``.errors()`` and ``.json()`` still carry each error's
``input``. For a ``SecretStr`` field supplied as a raw string and then rejected
(length, pattern, or validator), pydantic-core records that plaintext as the
error ``input`` — so these two methods leaked the secret even though
``str()``/``repr()`` were clean (follow-up to #1552/#1911/#2522, which fixed
``DatabaseConnection`` and the ``str()``/``repr()`` vectors).

Each case is non-vacuous: it asserts the ``ValidationError`` was actually raised
*about the secret field* (the field name appears in the error output) while the
sentinel plaintext does not. Tamper check: revert any model to ``BaseModel``
(dropping ``SecretScrubModel``), or delete ``_wrap_secret_inputs`` /
``__setattr__`` from the mixin, and the matching cases go RED.
"""

import json

import pytest
from pydantic import ValidationError

from siege_utilities.config.models.actor_types import User
from siege_utilities.config.models.credential import Credential
from siege_utilities.config.models.oauth_integration import OAuthIntegration
from siege_utilities.config.models.social_media_account import SocialMediaAccount
from siege_utilities.config.models.user_profile import UserProfile

pytestmark = pytest.mark.unit

# Synthetic fixtures built at runtime; never live credentials.
SENTINEL = "Sentinel2523-"
CREDENTIAL = dict(name="warehouse", credential_type="username_password", service="database")
OAUTH = dict(name="google", provider="google", service="analytics",
             client_id="public-client-id", client_secret="sentinel-client-secret",
             redirect_uri="https://example.com/callback")
SOCIAL = dict(platform="twitter", account_id="etl", account_name="ETL",
              access_token="sentinel-social-access-token")
PERSON_USER = dict(person_id="etl", name="ETL User", email="etl@example.com", username="etl")

# (model, valid-base-kwargs, secret-field, max_length) — an overlong value is
# rejected by the field's length constraint while carrying the sentinel.
OVERLONG_CASES = [
    *((Credential, CREDENTIAL, field, limit) for field, limit in
      (("password", 500), ("api_key", 500), ("token", 1000), ("secret", 500))),
    *((OAuthIntegration, OAUTH, field, limit) for field, limit in
      (("client_secret", 200), ("access_token", 2000), ("refresh_token", 2000))),
    *((SocialMediaAccount, SOCIAL, field, 500) for field in ("access_token", "refresh_token")),
    *((UserProfile, {}, field, limit) for field, limit in
      (("google_analytics_key", 100), ("facebook_business_key", 100),
       ("census_api_key", 100), ("postgresql_connection", 500))),
    *((User, PERSON_USER, field, limit) for field, limit in
      (("google_analytics_key", 100), ("facebook_business_key", 100),
       ("census_api_key", 100), ("postgresql_connection", 500))),
]


def _assert_no_leak(caught, secret, field):
    """The error is real (names the field) but never echoes the plaintext."""
    error = caught.value
    errors_blob = json.dumps(error.errors(), default=str)
    json_blob = error.json()
    # Non-vacuous: the ValidationError is genuinely about this secret field.
    assert any(field in err["loc"] for err in error.errors()), error.errors()
    # The sentinel plaintext must appear in none of the error surfaces.
    assert secret not in errors_blob, f"{field} leaked via .errors()"
    assert secret not in json_blob, f"{field} leaked via .json()"
    assert secret not in str(error)
    assert secret not in repr(error)


@pytest.mark.parametrize("model,base,field,limit", OVERLONG_CASES)
def test_overlong_secret_absent_from_errors_and_json(model, base, field, limit):
    secret = SENTINEL + "x" * limit
    with pytest.raises(ValidationError) as caught:
        model(**dict(base, **{field: secret}))
    _assert_no_leak(caught, secret, field)


def test_bad_format_secret_absent_from_errors_and_json():
    """A format/validator rejection (not length) also records the masked input."""
    secret = SENTINEL + "!!!@@@###" + "a" * 20
    with pytest.raises(ValidationError) as caught:
        SocialMediaAccount(**dict(SOCIAL, access_token=secret))
    _assert_no_leak(caught, secret, "access_token")


@pytest.mark.parametrize("model,base,field,limit", OVERLONG_CASES)
def test_overlong_secret_assignment_does_not_leak(model, base, field, limit):
    """validate_assignment path: a rejected raw-string assignment stays masked."""
    instance = model(**base)
    secret = SENTINEL + "x" * limit
    with pytest.raises(ValidationError) as caught:
        setattr(instance, field, secret)
    _assert_no_leak(caught, secret, field)
