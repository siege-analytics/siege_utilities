"""
Zoho CRM connector — OAuth, connection management, and CRUD.

Supports OAuth 2.0 self-client (server-to-server) and web-based flows
for the Zoho CRM v6 API. Supports the us, eu, in, au, jp, ca, sa and cn data
centers (see ``ZOHO_DATA_CENTERS``); after authentication, API calls go to
the ``api_domain`` the token response names when it is a known Zoho API host.

Rate limits vary by Zoho edition; the connector handles 429s with
exponential backoff. Refresh tokens in Zoho have a limited use count
before requiring re-authorization.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from urllib.parse import urlencode, urlparse

import pandas as pd

try:
    import requests

    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover
    REQUESTS_AVAILABLE = False

from siege_utilities.connectors._retry import (
    backoff_wait, rate_limit_error, retry_attempts, validate_wait_settings,
)
from siege_utilities.connectors._http import RefreshOn401
from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorRateLimitError,
    UpsertResult,
    _SecretRedactionMixin,
    sanitize_record,
)
from siege_utilities.connectors._query_utils import _validate_identifier


ZOHO_DATA_CENTERS: dict[str, dict[str, str]] = {
    "us": {
        "accounts_url": "https://accounts.zoho.com",
        "api_url": "https://www.zohoapis.com",
    },
    "eu": {
        "accounts_url": "https://accounts.zoho.eu",
        "api_url": "https://www.zohoapis.eu",
    },
    "in": {
        "accounts_url": "https://accounts.zoho.in",
        "api_url": "https://www.zohoapis.in",
    },
    "au": {
        "accounts_url": "https://accounts.zoho.com.au",
        "api_url": "https://www.zohoapis.com.au",
    },
    "jp": {
        "accounts_url": "https://accounts.zoho.jp",
        "api_url": "https://www.zohoapis.jp",
    },
    # Canada, Saudi Arabia and China (#1440). Accounts hosts per Zoho's OAuth
    # multi-DC page (ca, sa) and Zoho CRM's multi-DC page (cn).
    "ca": {
        "accounts_url": "https://accounts.zohocloud.ca",
        "api_url": "https://www.zohoapis.ca",
    },
    "sa": {
        "accounts_url": "https://accounts.zoho.sa",
        "api_url": "https://www.zohoapis.sa",
    },
    "cn": {
        "accounts_url": "https://accounts.zoho.com.cn",
        "api_url": "https://www.zohoapis.com.cn",
    },
}

# The token response's api_domain is used only when it names one of these
# hosts over HTTPS, since the access token is sent to it (#1440).
_ZOHO_API_HOSTS = frozenset(
    urlparse(dc["api_url"]).hostname for dc in ZOHO_DATA_CENTERS.values()
)


def _known_api_domain(api_domain: Any) -> str | None:
    """Return *api_domain* normalized if it is a known Zoho API origin."""
    if not isinstance(api_domain, str):
        return None
    parsed = urlparse(api_domain.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _ZOHO_API_HOSTS
        or parsed.port is not None
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    return f"https://{parsed.hostname}"

API_VERSION = "v6"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 2.0
TOKEN_REFRESH_MARGIN = timedelta(seconds=60)
BATCH_SIZE = 100

STANDARD_MODULES = [
    "Leads",
    "Contacts",
    "Accounts",
    "Deals",
    "Tasks",
    "Events",
    "Calls",
    "Campaigns",
]

DEFAULT_FIELDS: dict[str, list[str]] = {
    "Contacts": [
        "id", "First_Name", "Last_Name", "Email", "Phone", "Title",
        "Account_Name", "Department", "Mailing_Street", "Mailing_City",
        "Mailing_State", "Mailing_Zip", "Mailing_Country",
        "Created_Time", "Modified_Time",
    ],
    "Leads": [
        "id", "First_Name", "Last_Name", "Email", "Phone", "Company",
        "Title", "Lead_Status", "Lead_Source", "Industry",
        "Street", "City", "State", "Zip_Code", "Country",
        "Created_Time", "Modified_Time",
    ],
    "Accounts": [
        "id", "Account_Name", "Industry", "Website", "Annual_Revenue",
        "Employees", "Billing_Street", "Billing_City",
        "Billing_State", "Billing_Code", "Billing_Country",
        "Phone", "Account_Type", "Created_Time", "Modified_Time",
    ],
    "Deals": [
        "id", "Deal_Name", "Stage", "Amount", "Closing_Date",
        "Probability", "Owner", "Type", "Lead_Source",
        "Account_Name", "Created_Time", "Modified_Time",
    ],
    "Tasks": [
        "id", "Subject", "Description", "Status", "Priority",
        "Due_Date", "Who_Id", "What_Id", "Owner",
        "Created_Time", "Modified_Time",
    ],
    "Events": [
        "id", "Event_Title", "Description", "Start_DateTime", "End_DateTime",
        "Who_Id", "What_Id", "Owner",
        "Created_Time", "Modified_Time",
    ],
}

__all__ = ["ZohoConnector"]


def _lookup_id(record: dict[str, Any], field: str) -> str | None:
    """Read a flattened lookup's companion ID or a raw lookup dictionary."""
    value = record.get(f"{field}_id")
    if value is None and isinstance(record.get(field), dict):
        value = record[field].get("id")
    return str(value) if value is not None else None


# Zoho subform identity/control fields that must never be forwarded as a JSON
# null inside a nested row: a null ``id`` makes Zoho APPEND a subform row
# instead of updating the existing one, and ``_delete`` is a destructive
# per-row delete marker. The shared sanitizer now preserves a nested explicit
# null (rather than dropping it), so such a null would reach the API and
# silently change update/delete intent (#1816). Ordinary nullable data leaves
# are unaffected — only these control keys are policed.
_ZOHO_CONTROL_FIELDS = ("id", "_delete")
# Literal per-field messages (no interpolation) — a connector raise must not
# interpolate raw values (R-1846 raise/log redaction contract). The offending
# field is one of exactly two known keys, so a literal message per key keeps
# the diagnostic specific without interpolation.
_ZOHO_CONTROL_NULL_MSG = {
    "id": (
        "Zoho subform control field 'id' is null: a null 'id' appends a new "
        "row instead of updating the existing one. Provide the existing row "
        "id or omit the field entirely."
    ),
    "_delete": (
        "Zoho subform control field '_delete' is null: a null '_delete' "
        "deletes the row. Omit it unless you intend to delete the row."
    ),
}


def _assert_zoho_control_fields_safe(value: Any) -> None:
    """Raise :class:`ConnectorError` if a Zoho identity/control field is a null
    in a nested row, where a null would change update/delete intent.

    Walks the already-sanitized payload. Top-level missing fields are dropped
    by the sanitizer, so in practice this guards nested subform rows.
    """
    if isinstance(value, dict):
        for key, child in value.items():
            if key in _ZOHO_CONTROL_FIELDS and child is None:
                raise ConnectorError(_ZOHO_CONTROL_NULL_MSG[key])
            _assert_zoho_control_fields_safe(child)
    elif isinstance(value, list):
        for child in value:
            _assert_zoho_control_fields_safe(child)


class ZohoConnector(_SecretRedactionMixin):
    """Zoho CRM connector implementing ConnectorProtocol.

    Usage (Self-Client)::

        zoho = ZohoConnector(
            client_id=os.environ["ZOHO_CLIENT_ID"],
            client_secret=os.environ["ZOHO_CLIENT_SECRET"],
            refresh_token=os.environ["ZOHO_REFRESH_TOKEN"],
            data_center="us",
        )
        zoho.authenticate()
        contacts = zoho.get_objects("Contacts")

    Usage (Web Flow)::

        zoho = ZohoConnector(
            client_id=os.environ["ZOHO_CLIENT_ID"],
            client_secret=os.environ["ZOHO_CLIENT_SECRET"],
            data_center="us",
        )
        auth_url = zoho.get_authorization_url(
            redirect_uri="https://myapp/callback",
            scopes=["ZohoCRM.modules.ALL"],
        )
        zoho.authenticate_with_code(code="...", redirect_uri="https://myapp/callback")
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str | None = None,
        data_center: str = "us",
        timeout: float = DEFAULT_TIMEOUT,
        retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_retry_wait: float = 900.0,
    ) -> None:
        if not REQUESTS_AVAILABLE:  # pragma: no cover
            raise ImportError(
                "ZohoConnector requires `requests`. "
                "Install via `pip install siege-utilities`."
            )
        if not client_id or not client_secret:
            raise ValueError("client_id and client_secret are required.")
        if data_center not in ZOHO_DATA_CENTERS:
            raise ValueError(
                "Unknown data center. "
                f"Valid: {', '.join(ZOHO_DATA_CENTERS.keys())}"
            )

        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._dc = ZOHO_DATA_CENTERS[data_center]
        # Replaced by the token response's api_domain when that is a known
        # Zoho API host (#1440).
        self._api_url = self._dc["api_url"]
        self._data_center = data_center
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        validate_wait_settings(retry_backoff, max_retry_wait)
        self._retry_backoff = retry_backoff
        self._max_retry_wait = max_retry_wait

        self._access_token: str | None = None
        self._token_expires_at: datetime | None = None
        self._authenticated = False

        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "siege_utilities/ZohoConnector",
        })
        self._log.info("ZohoConnector initialised (dc: %s)", data_center)

    def close(self) -> None:
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    # ------------------------------------------------------------------
    # ConnectorProtocol — auth contract
    # ------------------------------------------------------------------

    @property
    def provider_name(self) -> str:
        return "zoho"

    def authenticate(self) -> None:
        """Authenticate using the refresh token (self-client flow)."""
        if self._refresh_token:
            self._refresh_access()
        else:
            raise ConnectorAuthError(
                "No refresh token. For the web flow, call "
                "get_authorization_url() then authenticate_with_code()."
            )

    def authenticate_with_code(
        self,
        code: str,
        redirect_uri: str,
    ) -> None:
        """Complete the OAuth 2.0 web-based flow.

        The authorization code is redacted from this call's diagnostics.
        """
        self._register_invocation_secret(code)
        token_url = f"{self._dc['accounts_url']}/oauth/v2/token"
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "redirect_uri": redirect_uri,
        }
        self._exchange_token(token_url, payload)
        self._log.info("Authenticated via web-based OAuth flow (dc: %s)", self._data_center)

    def get_authorization_url(
        self,
        redirect_uri: str,
        scopes: list[str] | None = None,
        state: str | None = None,
        access_type: str = "offline",
    ) -> str:
        """Generate the OAuth 2.0 authorization URL."""
        scope_str = ",".join(scopes) if scopes else "ZohoCRM.modules.ALL"
        params = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "scope": scope_str,
            "response_type": "code",
            "access_type": access_type,
        }
        if state:
            params["state"] = state
        query = urlencode(params)
        return f"{self._dc['accounts_url']}/oauth/v2/auth?{query}"

    def is_connected(self) -> bool:
        if not self._authenticated or not self._access_token:
            return False
        if (
            self._token_expires_at is not None
            and datetime.now(timezone.utc) + TOKEN_REFRESH_MARGIN >= self._token_expires_at
        ):
            return False
        return True

    def refresh_access_token(self) -> None:
        self._refresh_access()

    # ------------------------------------------------------------------
    # ConnectorProtocol — read operations
    # ------------------------------------------------------------------

    def list_object_types(self) -> list[str]:
        """Available Zoho CRM modules."""
        self._ensure_connected()
        path = f"/crm/{API_VERSION}/settings/modules"
        data = self.request("GET", path)
        modules = data.get("modules", [])
        return sorted(m["api_name"] for m in modules if m.get("api_supported"))

    def get_objects(
        self,
        object_type: str,
        *,
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Fetch records from a Zoho CRM module; None is unlimited, zero returns no rows."""
        selected_fields = fields or DEFAULT_FIELDS.get(object_type, ["id"])

        if filters:
            return self._coql_query(object_type, selected_fields, filters, limit)

        return self._list_records(object_type, selected_fields, limit)

    def get_custom_module_fields(self, module: str) -> list[dict[str, Any]]:
        """Discover fields for a custom module."""
        self._ensure_connected()
        path = f"/crm/{API_VERSION}/settings/fields"
        data = self.request("GET", path, params={"module": module})
        return data.get("fields", [])

    # ------------------------------------------------------------------
    # CRM model mapping helpers
    # ------------------------------------------------------------------

    def to_crm_contacts(self, df: pd.DataFrame) -> list:
        """Map contacts using account lookup IDs from flattened or raw records."""
        from siege_utilities.connectors._models import CRMAddress, CRMContact, _normalize_crm_record

        results: list[CRMContact] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            address = CRMAddress(
                street=r.get("Mailing_Street"),
                city=r.get("Mailing_City"),
                state=r.get("Mailing_State"),
                postal_code=r.get("Mailing_Zip"),
                country=r.get("Mailing_Country"),
            )
            extra_keys = set(r.keys()) - {
                "id", "First_Name", "Last_Name", "Email", "Phone",
                "Title", "Account_Name", "Account_Name_id", "Mailing_Street", "Mailing_City",
                "Mailing_State", "Mailing_Zip", "Mailing_Country",
            }
            results.append(CRMContact(
                id=str(r["id"]),
                first_name=r.get("First_Name"),
                last_name=r.get("Last_Name"),
                email=r.get("Email"),
                phone=r.get("Phone"),
                title=r.get("Title"),
                account_id=_lookup_id(r, "Account_Name"),
                address=address,
                source_system="zoho",
                source_id=str(r["id"]),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    def to_crm_accounts(self, df: pd.DataFrame) -> list:
        """Map to :class:`CRMAccount`; missing names use an empty string."""
        from siege_utilities.connectors._models import CRMAccount, CRMAddress, _normalize_crm_record
        from decimal import Decimal

        results: list[CRMAccount] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            address = CRMAddress(
                street=r.get("Billing_Street"),
                city=r.get("Billing_City"),
                state=r.get("Billing_State"),
                postal_code=r.get("Billing_Code"),
                country=r.get("Billing_Country"),
            )
            revenue = r.get("Annual_Revenue")
            employees = r.get("Employees")
            extra_keys = set(r.keys()) - {
                "id", "Account_Name", "Industry", "Website", "Annual_Revenue",
                "Employees", "Billing_Street", "Billing_City",
                "Billing_State", "Billing_Code", "Billing_Country",
            }
            results.append(CRMAccount(
                id=str(r["id"]),
                name=r.get("Account_Name") or "",
                industry=r.get("Industry"),
                website=r.get("Website"),
                revenue=Decimal(str(revenue)) if revenue is not None else None,
                employee_count=int(employees) if employees is not None else None,
                address=address,
                source_system="zoho",
                source_id=str(r["id"]),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    def to_crm_opportunities(self, df: pd.DataFrame) -> list:
        """Map deals with lookup IDs and Zoho's 0-100 probability scale.

        Lookups use companion ID columns or raw dictionaries, never display
        names. Missing names use an empty string.
        """
        from siege_utilities.connectors._models import CRMOpportunity, _normalize_crm_record
        from datetime import date as date_type
        from decimal import Decimal

        results: list[CRMOpportunity] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            amount = r.get("Amount")
            close_raw = r.get("Closing_Date")
            close_date = None
            if close_raw:
                if isinstance(close_raw, str):
                    close_date = date_type.fromisoformat(close_raw[:10])
                elif isinstance(close_raw, date_type):
                    close_date = close_raw

            probability = r.get("Probability")
            extra_keys = set(r.keys()) - {
                "id", "Deal_Name", "Stage", "Amount",
                "Closing_Date", "Probability", "Owner", "Account_Name",
                "Owner_id", "Account_Name_id",
            }
            results.append(CRMOpportunity(
                id=str(r["id"]),
                name=r.get("Deal_Name") or "",
                account_id=_lookup_id(r, "Account_Name"),
                stage=r.get("Stage"),
                amount=Decimal(str(amount)) if amount is not None else None,
                close_date=close_date,
                probability=float(probability) if probability is not None else None,
                owner_id=_lookup_id(r, "Owner"),
                source_system="zoho",
                source_id=str(r["id"]),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    # ------------------------------------------------------------------
    # ConnectorProtocol — write operations
    # ------------------------------------------------------------------

    def create_record(
        self, object_type: str, data: dict[str, Any]
    ) -> str:
        # object_type is interpolated into the REST path; validate it before
        # building the path, as the COQL read builder validates its module.
        _validate_identifier(object_type)
        path = f"/crm/{API_VERSION}/{object_type}"
        resp = self.request("POST", path, json_body={"data": [data]})
        results = resp.get("data", [])
        if not results or results[0].get("status") != "success":
            details = results[0] if results else resp
            msg = details.get("message", str(details))
            detail = self._safe_upstream_detail(msg)
            raise ConnectorError(
                f"Failed to create {self._redact_field(object_type)}" + (f": {detail}" if detail else "")
            )
        record_id = results[0]["details"]["id"]
        self._log.info("Created %s record: %s", self._redact_field(object_type), self._redact_field(record_id))
        return record_id

    def update_record(
        self, object_type: str, record_id: str, data: dict[str, Any]
    ) -> bool:
        # object_type is interpolated into the REST path; validate it before
        # building the path, as the COQL read builder validates its module.
        _validate_identifier(object_type)
        data["id"] = record_id
        path = f"/crm/{API_VERSION}/{object_type}"
        resp = self.request("PUT", path, json_body={"data": [data]})
        results = resp.get("data", [])
        if not results or results[0].get("status") != "success":
            details = results[0] if results else resp
            msg = details.get("message", str(details))
            detail = self._safe_upstream_detail(msg)
            raise ConnectorError(
                f"Failed to update {self._redact_field(object_type)}/{self._redact_field(record_id)}"
                + (f": {detail}" if detail else "")
            )
        self._log.info("Updated %s record: %s", object_type, self._redact_field(record_id))
        return True

    def upsert_records(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
    ) -> UpsertResult:
        """Batch upsert via Zoho record API (100 records per request).

        Missing values: each row is sanitized before sending. A top-level
        ``None``, NaN, NaT or ``pd.NA`` is omitted from that record, so the
        upsert does not send the field and does not clear it. To send a null,
        use ``update_record(object_type, record_id, {"Field": None})``;
        whether that clears the field depends on the field. Pandas dtype
        coercion can turn a ``None`` into NaN before sanitizing. Inside a
        nested dict, an explicit ``None`` is sent as JSON null for ordinary
        data fields, but a null subform identity/control field (``id`` or
        ``_delete``) is rejected with :class:`ConnectorError` because a null
        there changes update/delete intent (#1816); a NaN, NaT
        or ``pd.NA`` raises :class:`ConnectorError` before any upsert request.
        Missing list items are sent as null in place. Dates and timestamps are
        sent as ISO 8601 strings and numpy scalars as native Python values.
        A scalar that strict JSON cannot encode, such as infinity or a
        ``Decimal``, is sent as its string form (``"inf"``, ``"1.50"``) rather
        than raising.

        Raises:
            ConnectorAuthError: the session expired; raised for the whole
                call.
            ConnectorRateLimitError: an API rate limit was hit; raised for the
                whole call.
            ConnectorError: before any upsert request, a nested dict value is
                a missing pandas/numpy value, or a record holds an unsupported
                container, an invalid JSON key, a circular reference or
                nesting too deep to encode. Any other failed batch request is
                not raised: that batch's records are reported as failures in
                the returned :class:`UpsertResult`.
        """
        from siege_utilities.connectors._protocol import UpsertError

        # object_type is interpolated into the REST path; validate it before
        # building the path, as the COQL read builder validates its module.
        _validate_identifier(object_type)

        if records.empty:
            self._log.warning("upsert_records(%s): empty DataFrame", object_type)
            return UpsertResult(success_count=0, failure_count=0, redact=self._redact_field)

        record_dicts = [sanitize_record(row) for row in records.to_dict(orient="records")]
        # Reject a null identity/control field (subform id / _delete) before
        # any request — a preserved nested null would silently change
        # update/delete intent (#1816).
        for record in record_dicts:
            _assert_zoho_control_fields_safe(record)
        batches = [
            record_dicts[i:i + BATCH_SIZE]
            for i in range(0, len(record_dicts), BATCH_SIZE)
        ]

        all_created: list[str] = []
        all_updated: list[str] = []
        all_errors: list[UpsertError] = []
        total_success = 0
        total_failure = 0

        for batch_idx, batch in enumerate(batches):
            self._log.info(
                "upsert_records(%s): batch %d/%d (%d records)",
                object_type, batch_idx + 1, len(batches), len(batch),
            )
            path = f"/crm/{API_VERSION}/{object_type}/upsert"
            try:
                resp = self.request("POST", path, json_body={
                    "data": batch,
                    "duplicate_check_fields": [match_field],
                })
            except (ConnectorAuthError, ConnectorRateLimitError):
                raise
            except ConnectorError as exc:
                for i in range(len(batch)):
                    all_errors.append(UpsertError(
                        record_index=batch_idx * BATCH_SIZE + i,
                        message=str(exc),
                    ))
                total_failure += len(batch)
                continue

            for i, result in enumerate(resp.get("data", [])):
                if result.get("status") == "success":
                    total_success += 1
                    rec_id = result.get("details", {}).get("id", "")
                    action = result.get("action", "")
                    if action == "insert":
                        all_created.append(rec_id)
                    else:
                        all_updated.append(rec_id)
                else:
                    total_failure += 1
                    code = result.get("code")
                    all_errors.append(UpsertError(
                        record_index=batch_idx * BATCH_SIZE + i,
                        message=self._redact_field(result.get("message", "Unknown error")),
                        code=self._redact_field(code) if code is not None else None,
                    ))

        self._log.info(
            "upsert_records(%s): %d succeeded, %d failed",
            object_type, total_success, total_failure,
        )
        return UpsertResult(
            success_count=total_success,
            failure_count=total_failure,
            created_ids=all_created,
            updated_ids=all_updated,
            errors=all_errors,
            redact=self._redact_field,
        )

    # ------------------------------------------------------------------
    # Internal — list and COQL
    # ------------------------------------------------------------------

    def _list_records(
        self,
        module: str,
        fields: list[str],
        limit: int | None,
    ) -> pd.DataFrame:
        """List records via the records API with pagination."""
        if limit == 0:
            return self._records_to_dataframe([], fields)
        all_records: list[dict[str, Any]] = []
        page = 1
        page_token = None
        per_page = min(limit, 200) if limit is not None else 200

        while True:
            path = f"/crm/{API_VERSION}/{module}"
            params: dict[str, Any] = {
                "fields": ",".join(fields),
                "per_page": per_page,
            }
            if page_token:
                params["page_token"] = page_token
            else:
                params["page"] = page
            data = self.request("GET", path, params=params)
            records = data.get("data", [])
            if not records:
                break

            all_records.extend(records)
            self._log.info("Listed %s: page %d, %d records (total: %d)",
                     module, page, len(records), len(all_records))

            if limit is not None and len(all_records) >= limit:
                all_records = all_records[:limit]
                break

            info = data.get("info", {})
            if not info.get("more_records"):
                break
            next_token = info.get("next_page_token")
            if page_token and (not next_token or next_token == page_token):
                raise ConnectorError("Zoho pagination did not return a new page token.")
            page_token = next_token
            page += 1

        return self._records_to_dataframe(all_records, fields)

    def _coql_query(
        self,
        module: str,
        fields: list[str],
        filters: dict[str, Any],
        limit: int | None,
    ) -> pd.DataFrame:
        """Execute a COQL query for filtered access."""
        if limit == 0:
            return self._records_to_dataframe([], fields)
        _validate_identifier(module)
        field_clause = ", ".join(_validate_identifier(field, allow_dotted=True) for field in fields)
        where_parts: list[str] = []
        for key, value in filters.items():
            _validate_identifier(key, allow_dotted=True)
            if value is None:
                where_parts.append(f"{key} is null")
            elif isinstance(value, bool):
                where_parts.append(f"{key} = {'true' if value else 'false'}")
            elif isinstance(value, (int, float)):
                where_parts.append(f"{key} = {value}")
            elif isinstance(value, list):
                vals = ", ".join(f"'{self._coql_escape(str(v))}'" for v in value)
                where_parts.append(f"{key} in ({vals})")
            else:
                where_parts.append(f"{key} = '{self._coql_escape(str(value))}'")

        query = f"select {field_clause} from {module}"
        if where_parts:
            query += " where " + " and ".join(where_parts)

        path = f"/crm/{API_VERSION}/coql"
        all_records: list[dict[str, Any]] = []
        offset = 0

        while True:
            page_size = min(200, limit - len(all_records)) if limit is not None else 200
            paginated_query = f"{query} limit {offset}, {page_size}"
            data = self.request("POST", path, json_body={"select_query": paginated_query})
            records = data.get("data", [])
            if not records:
                break

            all_records.extend(records)
            self._log.info("COQL query: %d records (total: %d)", len(records), len(all_records))

            if limit is not None and len(all_records) >= limit:
                all_records = all_records[:limit]
                break

            if not data.get("info", {}).get("more_records"):
                break
            offset += len(records)

        return self._records_to_dataframe(all_records, fields)

    @staticmethod
    def _coql_escape(value: str) -> str:
        # Escape existing backslashes before adding escapes for delimiters.
        return (
            value.replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("(", "\\(")
            .replace(")", "\\)")
        )

    @staticmethod
    def _records_to_dataframe(
        records: list[dict[str, Any]],
        fields: list[str],
    ) -> pd.DataFrame:
        if not records:
            return pd.DataFrame(columns=fields)

        rows: list[dict[str, Any]] = []
        for rec in records:
            row: dict[str, Any] = {}
            for f in fields:
                val = rec.get(f)
                if isinstance(val, dict) and "id" in val:
                    row[f] = val.get("name", val.get("id"))
                    row[f"{f}_id"] = val["id"]
                else:
                    row[f] = val
            rows.append(row)
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------
    # HTTP plumbing
    # ------------------------------------------------------------------

    def _ensure_connected(self) -> None:
        if not self._authenticated:
            raise ConnectorAuthError("Not authenticated. Call authenticate() first.")
        if (
            self._token_expires_at is not None
            and datetime.now(timezone.utc) + TOKEN_REFRESH_MARGIN >= self._token_expires_at
        ):
            if self._refresh_token:
                self._log.info("Token expires soon or has expired, refreshing...")
                self._refresh_access()
            else:
                raise ConnectorAuthError("Access token expired. Re-authenticate.")

    def _refresh_access(self) -> None:
        """Refresh the access token via the refresh token grant."""
        if not self._refresh_token:
            raise ConnectorAuthError("No refresh token available.")
        token_url = f"{self._dc['accounts_url']}/oauth/v2/token"
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        self._exchange_token(token_url, payload)
        self._log.info("Access token refreshed (dc: %s)", self._data_center)

    def _exchange_token(self, token_url: str, payload: dict[str, str]) -> None:
        try:
            resp = self._session.post(
                token_url,
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=self._timeout,
            )
        except requests.exceptions.RequestException as exc:
            failure = type(exc).__name__
        else:
            failure = None
        if failure is not None:
            raise ConnectorAuthError(f"Token request failed: {failure}")

        if resp.status_code != 200:
            try:
                body = resp.json()
            except ValueError:
                body = None
            raw = body.get("error", resp.text) if isinstance(body, dict) else resp.text
            detail = self._safe_upstream_detail(raw)
            raise ConnectorAuthError(
                f"Zoho auth failed ({resp.status_code})"
                + (f": {detail}" if detail else "")
            )

        data = resp.json()
        if "error" in data:
            detail = self._safe_upstream_detail(data["error"])
            raise ConnectorAuthError(
                "Zoho auth error" + (f": {detail}" if detail else "")
            )

        self._access_token = data["access_token"]
        if "refresh_token" in data:
            self._refresh_token = data["refresh_token"]
        # Zoho documents api_domain as the base URL for API calls (#1440).
        # It is trusted only when it names a known Zoho API host over HTTPS,
        # because the access token is sent there.
        if "api_domain" in data:
            api_domain = _known_api_domain(data["api_domain"])
            if api_domain is not None:
                self._api_url = api_domain
            else:
                self._log.warning(
                    "Ignoring Zoho api_domain %r: not a known Zoho API host; "
                    "keeping %s",
                    self._safe_upstream_detail(str(data["api_domain"])),
                    self._api_url,
                )
        self._session.headers["Authorization"] = f"Zoho-oauthtoken {self._access_token}"
        self._authenticated = True

        expires_in = data.get("expires_in", 3600)
        self._token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request to the Zoho CRM API."""
        self._ensure_connected()
        url = f"{self._api_url}{path}"
        last_failure = "HTTP error"

        auth = RefreshOn401(self.refresh_access_token if self._refresh_token else None)
        attempts = retry_attempts(method, self._retry_attempts)
        max_retry_wait = getattr(self, "_max_retry_wait", 900.0)
        for attempt in range(1, attempts + 1):
            transport_failed = False
            try:
                while True:
                    resp = self._session.request(
                        method, url,
                        params=dict(params) if params else None,
                        json=json_body,
                        timeout=self._timeout,
                    )
                    if not auth.retry(resp):
                        break
            except requests.exceptions.InvalidJSONError as exc:
                encoding_failure = type(exc).__name__
            except requests.exceptions.RequestException as exc:
                last_failure = type(exc).__name__
                self._log.warning(
                    "Zoho request attempt %d/%d failed: %s",
                    attempt, attempts, last_failure,
                )
                transport_failed = True
                encoding_failure = None
            else:
                encoding_failure = None

            if transport_failed:
                if attempt < attempts:
                    time.sleep(backoff_wait(self._retry_backoff, attempt, max_retry_wait))
                continue
            if encoding_failure is not None:
                raise ConnectorError(
                    f"Zoho JSON encoding failed: {encoding_failure}"
                ) from requests.exceptions.InvalidJSONError(encoding_failure)

            if resp.status_code in (401, 403):
                detail = self._extract_error(resp)
                raise ConnectorAuthError(
                    f"Zoho {resp.status_code}" + (f": {detail}" if detail else "")
                )

            if resp.status_code == 429:
                error = rate_limit_error(
                    resp.headers,
                    f"Zoho rate limit hit on {method} {self._redact_field(path)}.",
                    backoff_wait(self._retry_backoff, attempt, max_retry_wait),
                    max_retry_wait=max_retry_wait,
                )
                if attempt < attempts:
                    continue
                raise error

            if resp.status_code == 404:
                raise ConnectorNotFoundError(
                    f"Zoho resource not found: {self._redact_field(path)}"
                )

            if 500 <= resp.status_code < 600:
                last_failure = f"HTTP {resp.status_code}"
                self._log.warning(
                    "Zoho %s %s 5xx %d attempt %d/%d",
                    method, self._redact_field(path), resp.status_code, attempt, attempts,
                )
                if attempt < attempts:
                    time.sleep(backoff_wait(self._retry_backoff, attempt, max_retry_wait))
                continue

            if resp.status_code == 204:
                return {}

            if not (200 <= resp.status_code < 300):
                detail = self._extract_error(resp)
                raise ConnectorError(
                    f"Zoho {resp.status_code}" + (f": {detail}" if detail else "")
                )

            try:
                return resp.json()
            except ValueError as exc:
                decoding_failure = type(exc).__name__
            raise ConnectorError(f"Zoho returned non-JSON: {decoding_failure}")

        raise ConnectorError(
            f"Zoho request failed after {attempts} "
            f"attempts: {last_failure}"
        )

    # Zoho error bodies use the default dict ``message``/``error`` shape, so
    # the shared _SecretRedactionMixin._extract_error / _raw_error_detail apply
    # unchanged (#2267). No per-connector override needed.
