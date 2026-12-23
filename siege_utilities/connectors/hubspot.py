"""
HubSpot CRM connector — OAuth, connection management, and CRUD.

Provides OAuth 2.0 authorization code flow and private app access token
auth for the HubSpot CRM v3 API. Implements the full
:class:`ConnectorProtocol` contract: auth, read (with search and
associations), and write-back (with batch and association management).

Rate limits:
- OAuth apps: 100 requests / 10 seconds
- Private apps: 200 requests / 10 seconds

Records are returned as DataFrames. Known object types can be mapped to
canonical :mod:`connectors._models` shapes via ``to_crm_contacts()``,
``to_crm_accounts()``, ``to_crm_opportunities()``.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from urllib.parse import quote, urlencode

import pandas as pd

from siege_utilities.connectors._query_utils import _validate_path_segment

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


HUBSPOT_API_BASE = "https://api.hubapi.com"
HUBSPOT_AUTH_BASE = "https://app.hubspot.com"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 2.0
TOKEN_REFRESH_MARGIN = timedelta(seconds=60)
BATCH_SIZE = 100


def _blank_to_none(value: Any) -> Any:
    """Return ``None`` for a missing or blank HubSpot cell, else the value.

    HubSpot returns ``""`` (empty string) for an unset numeric property, and a
    DataFrame can surface a missing cell as ``NaN``/``NA``. Both mean "no value"
    and must become ``None`` so a downstream ``Decimal()``/``int()`` conversion
    is skipped instead of raising ``InvalidOperation``/``ValueError`` (#2095 d).
    A genuinely non-numeric string (e.g. ``"abc"``) is returned unchanged, so
    the conversion still raises for real bad data.
    """
    if pd.api.types.is_scalar(value) and pd.isna(value):
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


def _hubspot_record_id(record: dict, props: dict) -> str:
    """Resolve a HubSpot record id to a string, or ``""`` when absent.

    Prefers the top-level ``id`` then ``properties.hs_object_id``. A missing or
    ``NaN`` value yields ``""`` rather than the text ``"None"`` or ``"nan"`` a
    bare ``str()`` would produce for a present-but-null cell (#2095 d).
    """
    for candidate in (record.get("id"), props.get("hs_object_id")):
        if candidate is None:
            continue
        if pd.api.types.is_scalar(candidate) and pd.isna(candidate):
            continue
        text = str(candidate)
        if text:
            return text
    return ""

STANDARD_OBJECTS = [
    "contacts",
    "companies",
    "deals",
    "tickets",
    "line_items",
    "products",
]

DEFAULT_PROPERTIES: dict[str, list[str]] = {
    "contacts": [
        "firstname", "lastname", "email", "phone", "jobtitle",
        "company", "lifecyclestage", "hs_lead_status",
        "address", "city", "state", "zip", "country",
        "createdate", "lastmodifieddate",
    ],
    "companies": [
        "name", "domain", "industry", "website", "annualrevenue",
        "numberofemployees", "phone", "type",
        "address", "city", "state", "zip", "country",
        "createdate", "lastmodifieddate",
    ],
    "deals": [
        "dealname", "dealstage", "amount", "closedate",
        "hs_deal_stage_probability", "hubspot_owner_id",
        "pipeline", "dealtype",
        "createdate", "lastmodifieddate",
    ],
    "tickets": [
        "subject", "content", "hs_ticket_priority",
        "hs_pipeline_stage", "hs_pipeline",
        "createdate", "lastmodifieddate", "closed_date",
    ],
}

__all__ = ["HubSpotConnector"]


class HubSpotConnector(_SecretRedactionMixin):
    """HubSpot CRM connector implementing ConnectorProtocol.

    Usage (Private App)::

        hs = HubSpotConnector(access_token=os.environ["HUBSPOT_TOKEN"])
        hs.authenticate()
        contacts = hs.get_objects("contacts")

    Usage (OAuth 2.0)::

        hs = HubSpotConnector(
            client_id=os.environ["HUBSPOT_CLIENT_ID"],
            client_secret=os.environ["HUBSPOT_CLIENT_SECRET"],
        )
        auth_url = hs.get_authorization_url(
            redirect_uri="https://myapp/callback",
            scopes=["crm.objects.contacts.read"],
        )
        # User visits auth_url, gets redirected with ?code=...
        hs.authenticate_with_code(code="...", redirect_uri="https://myapp/callback")
    """

    def __init__(
        self,
        *,
        access_token: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_retry_wait: float = 900.0,
    ) -> None:
        if not REQUESTS_AVAILABLE:  # pragma: no cover
            raise ImportError(
                "HubSpotConnector requires `requests`. "
                "Install via `pip install siege-utilities`."
            )
        if not access_token and not (client_id and client_secret):
            raise ValueError(
                "Provide either access_token (private app) or "
                "client_id + client_secret (OAuth)."
            )

        self._access_token = access_token
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token: str | None = None
        self._token_expires_at: datetime | None = None
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        validate_wait_settings(retry_backoff, max_retry_wait)
        self._retry_backoff = retry_backoff
        self._max_retry_wait = max_retry_wait
        self._authenticated = False
        self._is_private_app = access_token is not None

        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "siege_utilities/HubSpotConnector",
        })
        self._log.info("HubSpotConnector initialised (mode: %s)",
                 "private_app" if self._is_private_app else "oauth")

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
        return "hubspot"

    def authenticate(self) -> None:
        """Authenticate using the best available method.

        Private app tokens are validated immediately. OAuth requires
        calling ``authenticate_with_code()`` first.
        """
        if self._is_private_app:
            self._validate_token()
        else:
            raise ConnectorAuthError(
                "OAuth flow requires calling get_authorization_url() "
                "then authenticate_with_code(). For private app auth, "
                "provide access_token to the constructor."
            )

    def authenticate_with_code(
        self,
        code: str,
        redirect_uri: str,
    ) -> None:
        """Complete the OAuth 2.0 authorization code flow.

        The authorization code is redacted from this call's diagnostics.
        """
        self._register_invocation_secret(code)
        token_url = f"{HUBSPOT_AUTH_BASE}/oauth/v1/token"
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "redirect_uri": redirect_uri,
        }
        self._exchange_token(token_url, payload)
        self._log.info("Authenticated via OAuth authorization code flow")

    def get_authorization_url(
        self,
        redirect_uri: str,
        scopes: list[str] | None = None,
        state: str | None = None,
    ) -> str:
        """Generate the OAuth 2.0 authorization URL."""
        scope_str = " ".join(scopes) if scopes else "crm.objects.contacts.read"
        params = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "scope": scope_str,
        }
        if state:
            params["state"] = state
        query = urlencode(params, quote_via=quote)
        return f"{HUBSPOT_AUTH_BASE}/oauth/authorize?{query}"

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
        if not self._refresh_token:
            raise ConnectorAuthError(
                "No refresh token available. Re-authenticate."
            )
        token_url = f"{HUBSPOT_AUTH_BASE}/oauth/v1/token"
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        self._exchange_token(token_url, payload)
        self._log.info("Access token refreshed")

    # ------------------------------------------------------------------
    # ConnectorProtocol — read operations
    # ------------------------------------------------------------------

    def list_object_types(self) -> list[str]:
        """Available HubSpot object types."""
        return list(STANDARD_OBJECTS)

    def get_objects(
        self,
        object_type: str,
        *,
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Fetch records of *object_type* as a DataFrame.

        Args:
            object_type: HubSpot object type (``"contacts"``, etc.).
            fields: Properties to return. ``None`` uses defaults.
            filters: Key-value criteria for the Search API.
            limit: Maximum records. ``None`` for all; zero returns no rows.
                Searches raise ConnectorError if paging would exceed 10,000.
        """
        properties = fields or DEFAULT_PROPERTIES.get(object_type, [])

        if filters:
            return self._search_objects(object_type, properties, filters, limit)

        return self._list_objects(object_type, properties, limit)

    def get_associations(
        self,
        from_type: str,
        record_id: str,
        to_type: str,
    ) -> list[str]:
        """Get associated record IDs."""
        self._ensure_connected()
        _validate_path_segment(from_type)
        _validate_path_segment(record_id)
        _validate_path_segment(to_type)
        path = f"/crm/v3/objects/{from_type}/{record_id}/associations/{to_type}"
        data = self.request("GET", path)
        return [r["id"] for r in data.get("results", [])]

    # ------------------------------------------------------------------
    # CRM model mapping helpers
    # ------------------------------------------------------------------

    def to_crm_contacts(self, df: pd.DataFrame) -> list:
        from siege_utilities.connectors._models import CRMAddress, CRMContact, _normalize_crm_record

        results: list[CRMContact] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            props = r.get("properties", r)
            address = CRMAddress(
                street=props.get("address"),
                city=props.get("city"),
                state=props.get("state"),
                postal_code=props.get("zip"),
                country=props.get("country"),
            )
            extra_keys = set(props.keys()) - {
                "hs_object_id", "firstname", "lastname", "email", "phone",
                "jobtitle", "company", "associatedcompanyid", "address", "city",
                "state", "zip", "country",
            }
            record_id = _hubspot_record_id(r, props)
            # A contact's company association is returned as the
            # associatedcompanyid property; map it to account_id instead of
            # always None (#2095 d). Blank/missing stays None.
            associated_company = _blank_to_none(props.get("associatedcompanyid"))
            results.append(CRMContact(
                id=record_id,
                first_name=props.get("firstname"),
                last_name=props.get("lastname"),
                email=props.get("email"),
                phone=props.get("phone"),
                title=props.get("jobtitle"),
                account_id=str(associated_company) if associated_company is not None else None,
                address=address,
                source_system="hubspot",
                source_id=record_id,
                metadata={k: props[k] for k in extra_keys if props.get(k) is not None},
            ))
        return results

    def to_crm_accounts(self, df: pd.DataFrame) -> list:
        """Map to :class:`CRMAccount`; missing names use an empty string."""
        from siege_utilities.connectors._models import CRMAccount, CRMAddress, _normalize_crm_record
        from decimal import Decimal

        results: list[CRMAccount] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            props = r.get("properties", r)
            address = CRMAddress(
                street=props.get("address"),
                city=props.get("city"),
                state=props.get("state"),
                postal_code=props.get("zip"),
                country=props.get("country"),
            )
            revenue = _blank_to_none(props.get("annualrevenue"))
            employees = _blank_to_none(props.get("numberofemployees"))
            extra_keys = set(props.keys()) - {
                "hs_object_id", "name", "industry", "website", "annualrevenue",
                "numberofemployees", "address", "city", "state", "zip", "country",
            }
            record_id = _hubspot_record_id(r, props)
            results.append(CRMAccount(
                id=record_id,
                name=props.get("name") or "",
                industry=props.get("industry"),
                website=props.get("website"),
                revenue=Decimal(str(revenue)) if revenue is not None else None,
                employee_count=int(employees) if employees is not None else None,
                address=address,
                source_system="hubspot",
                source_id=record_id,
                metadata={k: props[k] for k in extra_keys if props.get(k) is not None},
            ))
        return results

    def to_crm_opportunities(self, df: pd.DataFrame) -> list:
        """Map deals, converting HubSpot's 0-1 probability fraction to 0-100.

        Missing names use an empty string.
        """
        from siege_utilities.connectors._models import CRMOpportunity, _normalize_crm_record
        from datetime import date as date_type
        from decimal import Decimal

        results: list[CRMOpportunity] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            props = r.get("properties", r)
            amount = _blank_to_none(props.get("amount"))
            close_date_raw = props.get("closedate")
            close_date = None
            if close_date_raw:
                if isinstance(close_date_raw, str):
                    close_date = date_type.fromisoformat(close_date_raw[:10])
                elif isinstance(close_date_raw, date_type):
                    close_date = close_date_raw

            probability = _blank_to_none(props.get("hs_deal_stage_probability"))
            extra_keys = set(props.keys()) - {
                "hs_object_id", "dealname", "dealstage", "amount",
                "closedate", "hs_deal_stage_probability", "hubspot_owner_id",
            }
            record_id = _hubspot_record_id(r, props)
            results.append(CRMOpportunity(
                id=record_id,
                name=props.get("dealname") or "",
                account_id=None,
                stage=props.get("dealstage"),
                amount=Decimal(str(amount)) if amount is not None else None,
                close_date=close_date,
                # Scale in Decimal: float(0.29) * 100 == 28.999999999999996. The
                # inner float() keeps the ValueError for non-numeric input, and
                # str() of a float is its shortest round-trip decimal ("0.29").
                probability=(
                    float(Decimal(str(float(probability))) * 100)
                    if probability is not None else None
                ),
                owner_id=props.get("hubspot_owner_id"),
                source_system="hubspot",
                source_id=record_id,
                metadata={k: props[k] for k in extra_keys if props.get(k) is not None},
            ))
        return results

    # ------------------------------------------------------------------
    # ConnectorProtocol — write operations
    # ------------------------------------------------------------------

    def create_record(
        self, object_type: str, data: dict[str, Any]
    ) -> str:
        # object_type/record_id are interpolated into the REST path; validate
        # as path segments — HubSpot ids are varied (custom object-type ids
        # like "2-12345", public ids like "Z7q!9xA"), so only breakout and
        # navigation characters are rejected, not _validate_identifier's set.
        _validate_path_segment(object_type)
        path = f"/crm/v3/objects/{object_type}"
        resp = self.request("POST", path, json_body={"properties": data})
        record_id = resp.get("id", "")
        if not record_id:
            raise ConnectorError(f"HubSpot create {self._redact_field(object_type)} returned no ID")
        self._log.info("Created %s record: %s", self._redact_field(object_type), self._redact_field(record_id))
        return record_id

    def update_record(
        self, object_type: str, record_id: str, data: dict[str, Any]
    ) -> bool:
        _validate_path_segment(object_type)
        _validate_path_segment(record_id)
        path = f"/crm/v3/objects/{object_type}/{record_id}"
        self.request("PATCH", path, json_body={"properties": data})
        self._log.info("Updated %s record: %s", object_type, self._redact_field(record_id))
        return True

    def upsert_records(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
    ) -> UpsertResult:
        """Batch upsert via HubSpot Batch API (100 records per request).

        Missing values: each row is sanitized before sending. A top-level
        ``None``, NaN, NaT or ``pd.NA`` is omitted from that record's
        properties, so the upsert does not send the property and does not
        clear it. To send a null, use
        ``update_record(object_type, record_id, {"property": None})``; whether
        that clears the property depends on the property. Pandas dtype
        coercion can turn a ``None`` into NaN before sanitizing. Inside a
        nested dict, an explicit ``None`` is sent as JSON null, and a NaN, NaT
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

        _validate_path_segment(object_type)
        if records.empty:
            self._log.warning("upsert_records(%s): empty DataFrame", object_type)
            return UpsertResult(success_count=0, failure_count=0, redact=self._redact_field)

        record_dicts = [sanitize_record(row) for row in records.to_dict(orient="records")]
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
            inputs = []
            # Map each record's match value to its global input index so a
            # per-record error in the response can be attributed to the real
            # row via its ``context`` (#1438 item 1), instead of the batch's
            # first row.
            index_by_id: dict[str, int] = {}
            for i, rec in enumerate(batch):
                match_val = rec.get(match_field)
                entry: dict[str, Any] = {"properties": rec, "idProperty": match_field}
                if match_val is not None:
                    entry["id"] = str(match_val)
                    index_by_id.setdefault(str(match_val), batch_idx * BATCH_SIZE + i)
                inputs.append(entry)

            path = f"/crm/v3/objects/{object_type}/batch/upsert"
            try:
                resp = self.request("POST", path, json_body={"inputs": inputs})
            except (ConnectorAuthError, ConnectorRateLimitError):
                raise
            except ConnectorError as exc:
                for i, _ in enumerate(batch):
                    all_errors.append(UpsertError(
                        record_index=batch_idx * BATCH_SIZE + i,
                        message=str(exc),
                    ))
                total_failure += len(batch)
                continue

            results = resp.get("results", [])
            total_success += len(results)
            for result in results:
                rec_id = result.get("id", "")
                if result.get("new"):
                    all_created.append(rec_id)
                else:
                    all_updated.append(rec_id)

            errors_resp = resp.get("errors", [])
            for err in errors_resp:
                total_failure += 1
                category = err.get("category")
                # Resolve the failing record from the error's context (the
                # idProperty values HubSpot echoes), falling back to the
                # batch's first row only when the context identifies nothing
                # mappable (#1438 item 1).
                context = err.get("context") or {}
                record_index = batch_idx * BATCH_SIZE
                for ctx_id in context.get("ids", []) or []:
                    if str(ctx_id) in index_by_id:
                        record_index = index_by_id[str(ctx_id)]
                        break
                all_errors.append(UpsertError(
                    record_index=record_index,
                    message=self._redact_field(err.get("message", "Unknown error")),
                    code=self._redact_field(category) if category is not None else None,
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
    # Association management
    # ------------------------------------------------------------------

    def create_association(
        self,
        from_type: str,
        from_id: str,
        to_type: str,
        to_id: str,
        association_type: str | None = None,
    ) -> None:
        """Create an association between two records."""
        for _seg in (from_type, from_id, to_type, to_id):
            _validate_path_segment(_seg)
        path = f"/crm/v3/objects/{from_type}/{from_id}/associations/{to_type}/{to_id}"
        body: list[dict[str, Any]] = []
        if association_type:
            body.append({
                "associationCategory": "HUBSPOT_DEFINED",
                "associationTypeId": association_type,
            })
        self.request("PUT", path, json_body=body)
        self._log.info("Associated %s/%s -> %s/%s", from_type, self._redact_field(from_id), to_type, self._redact_field(to_id))

    def remove_association(
        self,
        from_type: str,
        from_id: str,
        to_type: str,
        to_id: str,
    ) -> None:
        """Remove an association between two records."""
        for _seg in (from_type, from_id, to_type, to_id):
            _validate_path_segment(_seg)
        path = f"/crm/v3/objects/{from_type}/{from_id}/associations/{to_type}/{to_id}"
        self.request("DELETE", path)
        self._log.info("Removed association %s/%s -> %s/%s", from_type, self._redact_field(from_id), to_type, self._redact_field(to_id))

    def merge_contacts(self, primary_id: str, secondary_id: str) -> None:
        """Merge two contacts, keeping the primary."""
        path = "/crm/v3/objects/contacts/merge"
        self.request("POST", path, json_body={
            "primaryObjectId": primary_id,
            "objectIdToMerge": secondary_id,
        })
        self._log.info("Merged contact %s into %s", self._redact_field(secondary_id), self._redact_field(primary_id))

    # ------------------------------------------------------------------
    # Internal — list and search
    # ------------------------------------------------------------------

    def _list_objects(
        self,
        object_type: str,
        properties: list[str],
        limit: int | None,
    ) -> pd.DataFrame:
        """List objects via the CRM v3 list endpoint with cursor pagination."""
        _validate_path_segment(object_type)
        if limit == 0:
            return self._records_to_dataframe([], properties)
        all_records: list[dict[str, Any]] = []
        after: str | None = None
        page_limit = min(limit, 100) if limit is not None else 100

        while True:
            params: dict[str, Any] = {"limit": page_limit}
            if properties:
                params["properties"] = ",".join(properties)
            if after:
                params["after"] = after

            path = f"/crm/v3/objects/{object_type}"
            data = self.request("GET", path, params=params)
            results = data.get("results", [])
            all_records.extend(results)

            self._log.info("Listed %s: %d records (total so far: %d)",
                     object_type, len(results), len(all_records))

            if limit is not None and len(all_records) >= limit:
                all_records = all_records[:limit]
                break

            paging = data.get("paging", {})
            next_page = paging.get("next", {})
            after = next_page.get("after")
            if not after:
                break

        return self._records_to_dataframe(all_records, properties)

    def _search_objects(
        self,
        object_type: str,
        properties: list[str],
        filters: dict[str, Any],
        limit: int | None,
    ) -> pd.DataFrame:
        """Search objects, raising if pagination crosses the 10,000-result cap."""
        _validate_path_segment(object_type)
        if limit == 0:
            return self._records_to_dataframe([], properties)
        filter_groups = []
        search_filters = []
        for key, value in filters.items():
            if isinstance(value, list):
                search_filters.append({
                    "propertyName": key,
                    "operator": "IN",
                    "values": [str(v) for v in value],
                })
            elif value is None:
                search_filters.append({
                    "propertyName": key,
                    "operator": "NOT_HAS_PROPERTY",
                })
            else:
                search_filters.append({
                    "propertyName": key,
                    "operator": "EQ",
                    "value": str(value),
                })
        filter_groups.append({"filters": search_filters})

        all_records: list[dict[str, Any]] = []
        after: int = 0
        page_limit = min(limit, 100) if limit is not None else 100

        while True:
            body: dict[str, Any] = {
                "filterGroups": filter_groups,
                "properties": properties,
                "limit": min(page_limit, 10000 - after),
                "after": after,
            }
            path = f"/crm/v3/objects/{object_type}/search"
            data = self.request("POST", path, json_body=body)
            results = data.get("results", [])
            all_records.extend(results)

            self._log.info("Searched %s: %d results (total so far: %d)",
                     object_type, len(results), len(all_records))

            if limit is not None and len(all_records) >= limit:
                all_records = all_records[:limit]
                break

            paging = data.get("paging", {})
            next_page = paging.get("next", {})
            next_after = next_page.get("after")
            if not next_after:
                break
            after = int(next_after)
            if after >= 10000:
                raise ConnectorError(
                    "HubSpot search cannot page beyond the 10,000-result cap. "
                    "Narrow the search filters or use the unfiltered list endpoint."
                )

        return self._records_to_dataframe(all_records, properties)

    @staticmethod
    def _records_to_dataframe(
        records: list[dict[str, Any]],
        properties: list[str],
    ) -> pd.DataFrame:
        """Convert HubSpot API records to a DataFrame."""
        if not records:
            columns = ["id"] + properties
            return pd.DataFrame(columns=columns)

        rows: list[dict[str, Any]] = []
        for rec in records:
            row: dict[str, Any] = {"id": rec.get("id")}
            props = rec.get("properties", {})
            for p in properties:
                row[p] = props.get(p)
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
                self.refresh_access_token()
            else:
                raise ConnectorAuthError("Access token expired. Re-authenticate.")

    def _validate_token(self) -> None:
        """Validate a private app token by making a test API call."""
        self._session.headers["Authorization"] = f"Bearer {self._access_token}"
        self._authenticated = True
        try:
            self.request("GET", "/crm/v3/objects/contacts", params={"limit": 1})
        except Exception:
            self._authenticated = False
            raise
        self._log.info("Private app token validated")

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
            raw = body.get("message", resp.text) if isinstance(body, dict) else resp.text
            detail = self._safe_upstream_detail(raw)
            raise ConnectorAuthError(
                f"HubSpot auth failed ({resp.status_code})"
                + (f": {detail}" if detail else "")
            )

        data = resp.json()
        self._access_token = data["access_token"]
        self._refresh_token = data.get("refresh_token", self._refresh_token)
        self._session.headers["Authorization"] = f"Bearer {self._access_token}"
        self._authenticated = True

        expires_in = data.get("expires_in")
        if expires_in is not None:
            self._token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
        else:
            self._token_expires_at = datetime.now(timezone.utc) + timedelta(hours=6)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request to the HubSpot API."""
        self._ensure_connected()
        url = f"{HUBSPOT_API_BASE}{path}"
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
                    "HubSpot request attempt %d/%d failed: %s",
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
                    f"HubSpot JSON encoding failed: {encoding_failure}"
                ) from requests.exceptions.InvalidJSONError(encoding_failure)

            if resp.status_code in (401, 403):
                detail = self._extract_error(resp)
                raise ConnectorAuthError(
                    f"HubSpot {resp.status_code}" + (f": {detail}" if detail else "")
                )

            if resp.status_code == 429:
                error = rate_limit_error(
                    resp.headers,
                    f"HubSpot rate limit hit on {method} {self._redact_field(path)}.",
                    backoff_wait(self._retry_backoff, attempt, max_retry_wait),
                    max_retry_wait=max_retry_wait,
                )
                if attempt < attempts:
                    continue
                raise error

            if resp.status_code == 404:
                raise ConnectorNotFoundError(
                    f"HubSpot resource not found: {self._redact_field(path)}"
                )

            if 500 <= resp.status_code < 600:
                last_failure = f"HTTP {resp.status_code}"
                self._log.warning(
                    "HubSpot %s %s 5xx %d attempt %d/%d",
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
                    f"HubSpot {resp.status_code}" + (f": {detail}" if detail else "")
                )

            try:
                return resp.json()
            except ValueError as exc:
                decoding_failure = type(exc).__name__
            raise ConnectorError(f"HubSpot returned non-JSON: {decoding_failure}")

        raise ConnectorError(
            f"HubSpot request failed after {attempts} "
            f"attempts: {last_failure}"
        )

    # HubSpot error bodies use the default dict ``message``/``error`` shape, so
    # the shared _SecretRedactionMixin._extract_error / _raw_error_detail apply
    # unchanged (#2267). No per-connector override needed.
