"""
Salesforce CRM connector — OAuth, connection management, and read operations.

Provides OAuth 2.0 authentication (Web Server Flow and Username-Password
Flow), an authenticated HTTP client, and read operations for standard
Salesforce objects (Contact, Account, Opportunity, Lead, Case).

Records are returned as DataFrames. Known object types can be mapped to
canonical :mod:`connectors._models` shapes via ``to_crm_contacts()``,
``to_crm_accounts()``, ``to_crm_opportunities()``.

Two auth flows:
- **Web Server Flow** (production): interactive OAuth with redirect.
- **Username-Password Flow** (dev/CI): direct token grant.

Instance URL is discovered from the token response — callers never
hard-code ``na1.salesforce.com`` or similar.
"""

from __future__ import annotations

import csv
import io
import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlencode

import pandas as pd

try:
    import requests

    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover
    REQUESTS_AVAILABLE = False

from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    UpsertResult,
    _SecretRedactionMixin,
    sanitize_record,
)
from siege_utilities.connectors._retry import (
    backoff_wait, rate_limit_error, retry_attempts, validate_wait_settings,
)
from siege_utilities.connectors._http import RefreshOn401, request_raw
from siege_utilities.connectors._query_utils import _validate_identifier, _validate_record_id


PRODUCTION_LOGIN_URL = "https://login.salesforce.com"
SANDBOX_LOGIN_URL = "https://test.salesforce.com"
API_VERSION = "v60.0"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 2.0
TOKEN_REFRESH_MARGIN = timedelta(seconds=60)
BULK_THRESHOLD = 2000
BULK_POLL_INTERVAL = 5.0
BULK_TIMEOUT = 600.0

STANDARD_OBJECTS = [
    "Account",
    "Campaign",
    "Case",
    "Contact",
    "Lead",
    "Opportunity",
    "Task",
    "Event",
]

DEFAULT_FIELDS: dict[str, list[str]] = {
    "Contact": [
        "Id", "FirstName", "LastName", "Email", "Phone", "Title",
        "AccountId", "Department", "MailingStreet", "MailingCity",
        "MailingState", "MailingPostalCode", "MailingCountry",
        "CreatedDate", "LastModifiedDate",
    ],
    "Account": [
        "Id", "Name", "Industry", "Website", "AnnualRevenue",
        "NumberOfEmployees", "BillingStreet", "BillingCity",
        "BillingState", "BillingPostalCode", "BillingCountry",
        "Phone", "Type", "CreatedDate", "LastModifiedDate",
    ],
    "Opportunity": [
        "Id", "Name", "AccountId", "StageName", "Amount", "CloseDate",
        "Probability", "OwnerId", "Type", "LeadSource",
        "CreatedDate", "LastModifiedDate",
    ],
    "Lead": [
        "Id", "FirstName", "LastName", "Email", "Phone", "Company",
        "Title", "Status", "LeadSource", "Industry",
        "Street", "City", "State", "PostalCode", "Country",
        "CreatedDate", "LastModifiedDate",
    ],
    "Case": [
        "Id", "CaseNumber", "Subject", "Description", "Status",
        "Priority", "Type", "ContactId", "AccountId",
        "CreatedDate", "LastModifiedDate", "ClosedDate",
    ],
    "Campaign": [
        "Id", "Name", "Type", "Status", "StartDate", "EndDate",
        "BudgetedCost", "ActualCost", "NumberOfLeads", "NumberOfContacts",
        "CreatedDate", "LastModifiedDate",
    ],
    "Task": [
        "Id", "Subject", "Description", "Status", "Priority",
        "ActivityDate", "WhoId", "WhatId", "OwnerId",
        "CreatedDate", "LastModifiedDate",
    ],
    "Event": [
        "Id", "Subject", "Description", "StartDateTime", "EndDateTime",
        "WhoId", "WhatId", "OwnerId",
        "CreatedDate", "LastModifiedDate",
    ],
}

__all__ = ["SOQLQuery", "SalesforceConnector"]

_UNSET = object()


class SOQLQuery:
    """Fluent SOQL query builder.

    Usage::

        q = (SOQLQuery()
             .select("FirstName", "LastName", "Email")
             .from_("Contact")
             .where("Status", eq="Active")
             .where("Department", eq="Sales")
             .order_by("LastName")
             .limit(100))
        print(q.build())
        # SELECT FirstName, LastName, Email FROM Contact
        # WHERE Status = 'Active' AND Department = 'Sales'
        # ORDER BY LastName ASC LIMIT 100
    """

    def __init__(self) -> None:
        self._fields: list[str] = []
        self._object_type: str | None = None
        self._conditions: list[str] = []
        self._order_clauses: list[str] = []
        self._limit_val: int | None = None
        self._offset_val: int | None = None

    def select(self, *fields: str) -> SOQLQuery:
        """Add fields to the SELECT clause."""
        validated = [_validate_identifier(field, allow_dotted=True) for field in fields]
        self._fields.extend(validated)
        return self

    def from_(self, object_type: str) -> SOQLQuery:
        """Set the FROM object type."""
        self._object_type = _validate_identifier(object_type)
        return self

    def where(
        self,
        field: str,
        *,
        eq: Any = _UNSET,
        ne: Any = _UNSET,
        gt: Any = _UNSET,
        gte: Any = _UNSET,
        lt: Any = _UNSET,
        lte: Any = _UNSET,
        in_: list | None = None,
        not_in: list | None = None,
        like: str | None = None,
        is_null: bool | None = None,
    ) -> SOQLQuery:
        """Add a WHERE condition.

        Supports equality, comparison, IN, NOT IN, LIKE, and null checks.
        Multiple calls are joined with AND.
        """
        _validate_identifier(field, allow_dotted=True)
        if eq is not _UNSET:
            self._conditions.append(f"{field} = {_soql_literal(eq)}")
        if ne is not _UNSET:
            self._conditions.append(f"{field} != {_soql_literal(ne)}")
        if gt is not _UNSET:
            self._conditions.append(f"{field} > {_soql_literal(gt)}")
        if gte is not _UNSET:
            self._conditions.append(f"{field} >= {_soql_literal(gte)}")
        if lt is not _UNSET:
            self._conditions.append(f"{field} < {_soql_literal(lt)}")
        if lte is not _UNSET:
            self._conditions.append(f"{field} <= {_soql_literal(lte)}")
        if in_ is not None:
            vals = ", ".join(_soql_literal(v) for v in in_)
            self._conditions.append(f"{field} IN ({vals})")
        if not_in is not None:
            vals = ", ".join(_soql_literal(v) for v in not_in)
            self._conditions.append(f"{field} NOT IN ({vals})")
        if like is not None:
            self._conditions.append(f"{field} LIKE {_soql_literal(like)}")
        if is_null is True:
            self._conditions.append(f"{field} = null")
        elif is_null is False:
            self._conditions.append(f"{field} != null")
        return self

    def where_raw(self, condition: str) -> SOQLQuery:
        """Add a raw SOQL WHERE condition string."""
        self._conditions.append(condition)
        return self

    def order_by(self, field: str, *, desc: bool = False) -> SOQLQuery:
        """Add an ORDER BY clause."""
        _validate_identifier(field, allow_dotted=True)
        direction = "DESC" if desc else "ASC"
        self._order_clauses.append(f"{field} {direction}")
        return self

    def limit(self, n: int) -> SOQLQuery:
        """Set the LIMIT value."""
        self._limit_val = int(n)
        return self

    def offset(self, n: int) -> SOQLQuery:
        """Set the OFFSET value."""
        self._offset_val = int(n)
        return self

    def build(self) -> str:
        """Build the SOQL query string.

        Raises:
            ValueError: If no object type or fields are set.
        """
        if not self._object_type:
            raise ValueError("SOQLQuery requires from_() to set the object type.")
        if not self._fields:
            raise ValueError("SOQLQuery requires at least one field via select().")

        parts = [f"SELECT {', '.join(self._fields)} FROM {self._object_type}"]

        if self._conditions:
            parts.append("WHERE " + " AND ".join(self._conditions))

        if self._order_clauses:
            parts.append("ORDER BY " + ", ".join(self._order_clauses))

        if self._limit_val is not None:
            parts.append(f"LIMIT {self._limit_val}")

        if self._offset_val is not None:
            parts.append(f"OFFSET {self._offset_val}")

        return " ".join(parts)

    def __str__(self) -> str:
        return self.build()


def _soql_temporal(value: Any) -> Optional[str]:
    """Render a date or datetime as an unquoted SOQL literal (#1430).

    SOQL date and dateTime literals are not quoted. A ``datetime`` becomes
    ``YYYY-MM-DDThh:mm:ssZ`` in UTC; fractional seconds are dropped, since
    the documented dateTime formats carry whole seconds, so a ``>`` filter
    may also match records earlier in the same second. A naive ``datetime``
    raises ``ValueError``: SOQL compares in UTC, and a naive value has no
    stated zone. A ``date`` becomes ``YYYY-MM-DD``. Returns ``None`` for any
    other value.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                "SOQL dateTime value is naive; pass a timezone-aware "
                "datetime (for example with tzinfo=timezone.utc)"
            )
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return None


def _soql_number(value: Any) -> str:
    """Render an int or float; non-finite floats raise (#1430)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("SOQL has no literal for a non-finite number")
    return str(value)


def _soql_literal(value: Any) -> str:
    """Convert a Python value to a SOQL literal.

    Dates and datetimes are unquoted (see :func:`_soql_temporal`); NaN and
    infinity raise ``ValueError``.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _soql_number(value)
    temporal = _soql_temporal(value)
    if temporal is not None:
        return temporal
    escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


class SalesforceConnector(_SecretRedactionMixin):
    """Salesforce CRM connector implementing ConnectorProtocol.

    Usage (Username-Password Flow)::

        from siege_utilities.connectors.salesforce import SalesforceConnector

        sf = SalesforceConnector(
            client_id=os.environ["SF_CLIENT_ID"],
            client_secret=os.environ["SF_CLIENT_SECRET"],
            username=os.environ["SF_USERNAME"],
            password=os.environ["SF_PASSWORD"],
            security_token=os.environ["SF_SECURITY_TOKEN"],
        )
        sf.authenticate()
        print(sf.instance_url)

    Usage (Web Server Flow)::

        sf = SalesforceConnector(
            client_id=os.environ["SF_CLIENT_ID"],
            client_secret=os.environ["SF_CLIENT_SECRET"],
        )
        auth_url = sf.get_authorization_url(redirect_uri="https://myapp/callback")
        # User visits auth_url, gets redirected with ?code=...
        sf.authenticate_with_code(code="...", redirect_uri="https://myapp/callback")
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        username: str | None = None,
        password: str | None = None,
        security_token: str | None = None,
        login_url: str | None = None,
        sandbox: bool = False,
        timeout: float = DEFAULT_TIMEOUT,
        retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_retry_wait: float = 900.0,
        bulk_timeout: float = BULK_TIMEOUT,
    ) -> None:
        if not REQUESTS_AVAILABLE:  # pragma: no cover
            raise ImportError(
                "SalesforceConnector requires `requests`. "
                "Install via `pip install siege-utilities`."
            )
        if not client_id or not client_secret:
            raise ValueError("client_id and client_secret are required.")

        self._client_id = client_id
        self._client_secret = client_secret
        self._username = username
        self._password = password
        self._security_token = security_token or ""
        self._login_url = login_url or (SANDBOX_LOGIN_URL if sandbox else PRODUCTION_LOGIN_URL)
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        validate_wait_settings(retry_backoff, max_retry_wait)
        self._retry_backoff = retry_backoff
        self._max_retry_wait = max_retry_wait
        self._bulk_timeout = bulk_timeout

        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._instance_url: str | None = None
        self._token_expires_at: datetime | None = None
        self._authenticated = False

        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "siege_utilities/SalesforceConnector",
        })
        self._log.info("SalesforceConnector initialised (login: %s)", self._login_url)

    def close(self) -> None:
        """Close the underlying HTTP session."""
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
        return "salesforce"

    @property
    def instance_url(self) -> str | None:
        """The Salesforce instance URL discovered during authentication."""
        return self._instance_url

    def authenticate(self) -> None:
        """Authenticate using the best available flow.

        If ``username`` and ``password`` were provided, uses the
        Username-Password Flow. Otherwise raises with guidance to use
        ``authenticate_with_code()`` for the Web Server Flow.
        """
        if self._username and self._password:
            self._authenticate_password()
        else:
            raise ConnectorAuthError(
                "No username/password provided. For the Web Server Flow, "
                "call get_authorization_url() then authenticate_with_code(). "
                "For the Username-Password Flow, provide username, password, "
                "and security_token to the constructor."
            )

    def authenticate_with_code(
        self,
        code: str,
        redirect_uri: str,
    ) -> None:
        """Complete the OAuth 2.0 Web Server Flow with an authorization code.

        The authorization code is redacted from this call's diagnostics.
        """
        self._register_invocation_secret(code)
        token_url = f"{self._login_url}/services/oauth2/token"
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "redirect_uri": redirect_uri,
        }
        self._exchange_token(token_url, payload)
        self._log.info(
            "Authenticated via Web Server Flow (instance: %s)",
            self._redact_field(self._instance_url),
        )

    def get_authorization_url(
        self,
        redirect_uri: str,
        state: str | None = None,
    ) -> str:
        """Generate the OAuth 2.0 authorization URL for the Web Server Flow."""
        params = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
        }
        if state:
            params["state"] = state
        query = urlencode(params)
        return f"{self._login_url}/services/oauth2/authorize?{query}"

    def is_connected(self) -> bool:
        """Whether the connector has an active, authenticated session."""
        if not self._authenticated or not self._access_token:
            return False
        if (
            self._token_expires_at is not None
            and datetime.now(timezone.utc) + TOKEN_REFRESH_MARGIN >= self._token_expires_at
        ):
            return False
        return True

    def refresh_access_token(self) -> None:
        """Refresh the access token using the stored refresh token."""
        if not self._refresh_token:
            raise ConnectorAuthError(
                "No refresh token available. Re-authenticate using "
                "authenticate() or authenticate_with_code()."
            )
        token_url = f"{self._login_url}/services/oauth2/token"
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        self._exchange_token(token_url, payload)
        self._log.info(
            "Access token refreshed (instance: %s)",
            self._redact_field(self._instance_url),
        )

    # ------------------------------------------------------------------
    # ConnectorProtocol — read operations
    # ------------------------------------------------------------------

    def list_object_types(self) -> list[str]:
        """Available Salesforce standard object types."""
        self._ensure_connected()
        path = f"/services/data/{API_VERSION}/sobjects"
        data = self.request("GET", path)
        names = sorted(obj["name"] for obj in data.get("sobjects", []) if obj.get("queryable"))
        self._log.info("Discovered %d queryable object types", len(names))
        return names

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
            object_type: Salesforce object API name (``"Contact"``, etc.).
            fields: Columns to return. ``None`` uses the default set for
                known objects, or ``["Id"]`` for unknown objects.
            filters: Key-value criteria translated to a SOQL WHERE clause.
                Values may be str, int, float, bool, None, or a list
                (translated to ``IN``).
            limit: Maximum records. ``None`` for all (paginated automatically).

        Returns:
            DataFrame with one row per record, columns matching *fields*.
            Empty DataFrame (with correct columns) when no records match.
        """
        soql = self._build_soql(object_type, fields=fields, filters=filters, limit=limit)
        records = self._query_all(soql)
        selected_fields = fields or DEFAULT_FIELDS.get(object_type, ["Id"])
        if not records:
            self._log.warning("get_objects(%s): query returned 0 records", object_type)
            return pd.DataFrame(columns=selected_fields)

        cleaned = self._clean_records(records, selected_fields)
        df = pd.DataFrame(cleaned)
        self._log.info("get_objects(%s): returned %d records, %d fields", object_type, len(df), len(df.columns))
        return df

    def soql(self, query: str | SOQLQuery) -> pd.DataFrame:
        """Execute a raw SOQL string or :class:`SOQLQuery` and return a DataFrame.

        This is the escape hatch for queries that ``get_objects()`` can't
        express (subqueries, aggregate functions, relationship traversals).
        """
        soql_str = query.build() if isinstance(query, SOQLQuery) else query
        records = self._query_all(soql_str)
        if not records:
            self._log.warning("soql(): query returned 0 records")
            return pd.DataFrame()
        # Flatten parent-relationship objects to dotted columns so a selected
        # relationship field (e.g. Account.Name) comes back as the value under
        # an "Account.Name" column, not a nested dict under "Account"; and let
        # the DataFrame union every record's columns, so a field absent from the
        # first record (null/omitted there) is not dropped (#2095 c).
        cleaned = [self._flatten_query_record(rec) for rec in records]
        return pd.DataFrame(cleaned)

    @staticmethod
    def _flatten_query_record(record: dict[str, Any]) -> dict[str, Any]:
        """Flatten a SOQL record's parent-relationship objects to dotted keys.

        ``attributes`` metadata is dropped at every level. A nested value is
        treated as a parent relationship (and recursed with a dotted prefix)
        only when it is a dict carrying ``attributes`` -- the Salesforce shape
        for ``Account.Name``. Child sub-query results (dicts with ``records`` /
        ``totalSize``) and scalar values, including ``None``, are kept as-is,
        so a child relationship is not mangled into dotted columns.
        """
        flat: dict[str, Any] = {}
        for key, value in record.items():
            if key == "attributes":
                continue
            if isinstance(value, dict) and "attributes" in value:
                for nested_key, nested_value in SalesforceConnector._flatten_query_record(value).items():
                    flat[f"{key}.{nested_key}"] = nested_value
            else:
                flat[key] = value
        return flat

    # ------------------------------------------------------------------
    # CRM model mapping helpers
    # ------------------------------------------------------------------

    def to_crm_contacts(self, df: pd.DataFrame) -> list:
        """Map a Contact DataFrame to a list of :class:`CRMContact`."""
        from siege_utilities.connectors._models import CRMAddress, CRMContact, _normalize_crm_record

        results: list[CRMContact] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            address = CRMAddress(
                street=r.get("MailingStreet"),
                city=r.get("MailingCity"),
                state=r.get("MailingState"),
                postal_code=r.get("MailingPostalCode"),
                country=r.get("MailingCountry"),
            )
            extra_keys = set(r.keys()) - {
                "Id", "FirstName", "LastName", "Email", "Phone",
                "Title", "AccountId", "MailingStreet", "MailingCity",
                "MailingState", "MailingPostalCode", "MailingCountry",
            }
            results.append(CRMContact(
                id=r["Id"],
                first_name=r.get("FirstName"),
                last_name=r.get("LastName"),
                email=r.get("Email"),
                phone=r.get("Phone"),
                title=r.get("Title"),
                account_id=r.get("AccountId"),
                address=address,
                source_system="salesforce",
                source_id=r["Id"],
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
                street=r.get("BillingStreet"),
                city=r.get("BillingCity"),
                state=r.get("BillingState"),
                postal_code=r.get("BillingPostalCode"),
                country=r.get("BillingCountry"),
            )
            revenue = r.get("AnnualRevenue")
            extra_keys = set(r.keys()) - {
                "Id", "Name", "Industry", "Website", "AnnualRevenue",
                "NumberOfEmployees", "BillingStreet", "BillingCity",
                "BillingState", "BillingPostalCode", "BillingCountry",
            }
            results.append(CRMAccount(
                id=r["Id"],
                name=r.get("Name") or "",
                industry=r.get("Industry"),
                website=r.get("Website"),
                revenue=Decimal(str(revenue)) if revenue is not None else None,
                employee_count=int(r["NumberOfEmployees"]) if r.get("NumberOfEmployees") is not None else None,
                address=address,
                source_system="salesforce",
                source_id=r["Id"],
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    def to_crm_opportunities(self, df: pd.DataFrame) -> list:
        """Map opportunities, retaining Salesforce's 0-100 probability scale.

        Missing names use an empty string.
        """
        from siege_utilities.connectors._models import CRMOpportunity, _normalize_crm_record
        from datetime import date as date_type
        from decimal import Decimal

        results: list[CRMOpportunity] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            amount = r.get("Amount")
            close_date_raw = r.get("CloseDate")
            close_date = None
            if close_date_raw:
                if isinstance(close_date_raw, str):
                    close_date = date_type.fromisoformat(close_date_raw)
                elif isinstance(close_date_raw, date_type):
                    close_date = close_date_raw

            extra_keys = set(r.keys()) - {
                "Id", "Name", "AccountId", "StageName", "Amount",
                "CloseDate", "Probability", "OwnerId",
            }
            results.append(CRMOpportunity(
                id=r["Id"],
                name=r.get("Name") or "",
                account_id=r.get("AccountId"),
                stage=r.get("StageName"),
                amount=Decimal(str(amount)) if amount is not None else None,
                close_date=close_date,
                probability=float(r["Probability"]) if r.get("Probability") is not None else None,
                owner_id=r.get("OwnerId"),
                source_system="salesforce",
                source_id=r["Id"],
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    # ------------------------------------------------------------------
    # ConnectorProtocol — write operations
    # ------------------------------------------------------------------

    COMPOSITE_BATCH_SIZE = 25

    def create_record(
        self, object_type: str, data: dict[str, Any]
    ) -> str:
        """Create a single record; return its ID.

        Raises:
            ConnectorError: Validation or API failure.
        """
        # object_type is interpolated into the REST path; validate it before
        # building the path, as the composite-upsert write sink does (#2228).
        _validate_identifier(object_type)
        path = f"/services/data/{API_VERSION}/sobjects/{object_type}"
        resp = self.request("POST", path, json_body=data)
        if not resp.get("success"):
            errors = resp.get("errors", [])
            msg = errors[0].get("message", str(errors)) if errors else "Unknown error"
            detail = self._safe_upstream_detail(msg)
            raise ConnectorError(
                f"Failed to create {self._redact_field(object_type)}" + (f": {detail}" if detail else "")
            )
        record_id = resp["id"]
        self._log.info("Created %s record: %s", self._redact_field(object_type), self._redact_field(record_id))
        return record_id

    def update_record(
        self, object_type: str, record_id: str, data: dict[str, Any]
    ) -> bool:
        """Update a single record; return True on success.

        Raises on failure — never returns False silently (SU-1).
        """
        # Both object_type and record_id are interpolated into the REST path;
        # validate them before building it, as the composite-upsert write sink
        # validates its identifiers (#2228).
        _validate_identifier(object_type)
        _validate_record_id(record_id)
        path = f"/services/data/{API_VERSION}/sobjects/{object_type}/{record_id}"
        self.request("PATCH", path, json_body=data)
        self._log.info("Updated %s record: %s", object_type, self._redact_field(record_id))
        return True

    def upsert_records(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
        *,
        force_bulk: bool = False,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> UpsertResult:
        """Bulk create-or-update from a DataFrame.

        Automatically routes to Bulk API v2 for datasets > 2000 records
        or when *force_bulk* is True. Smaller datasets use the Composite
        SObject Collections endpoint (25 records per request).

        Missing values: each row is sanitized before sending. A top-level
        ``None``, NaN, NaT or ``pd.NA`` is omitted from that record, so the
        upsert does not send the field and does not clear it; in a Bulk API
        upload the CSV keeps every column header and writes a blank cell for
        it. To send a top-level null, use
        ``update_record(object_type, record_id, {"Field": None})``; whether
        that clears the field depends on the field. Pandas dtype coercion can
        turn a ``None`` into NaN before sanitizing. On either path, inside a
        nested dict a NaN, NaT or ``pd.NA`` raises :class:`ConnectorError`
        before any upsert request (for a Bulk API upload, before the job is
        created).

        Nested values are sent as JSON on both paths. The Composite path sends
        JSON directly; inside a nested dict an explicit ``None`` is sent as
        JSON null, and missing list items are sent as null in place. A Bulk API
        upload is CSV, and a nested dict or list is serialized into its cell as
        JSON text matching the Composite path, so ``{"Ref__c": "a", "Other":
        None}`` becomes the cell ``{"Ref__c": "a", "Other": null}`` and
        ``[1, None, float("nan")]`` becomes ``[1, null, null]`` (#2120). Dates
        and timestamps are sent as ISO 8601 strings and numpy scalars as native
        Python values. A scalar that strict JSON cannot encode, such as
        infinity or a ``Decimal``, is sent as its string form (``"inf"``,
        ``"1.50"``) rather than raising, on either path.

        Args:
            object_type: Salesforce object API name.
            records: DataFrame whose columns map to Salesforce fields.
            match_field: Field used to match existing records.
            force_bulk: Force Bulk API even for small datasets.
            progress_callback: Optional ``(status, processed, total)`` callback.

        Returns:
            :class:`UpsertResult` with per-record outcome. On the Composite
            path, if a batch fails mid-run, the batches already written are
            kept (their ids in ``created_ids`` / ``updated_ids`` and counted in
            ``success_count``) and every row not sent -- the failing batch and
            any batch after it -- is recorded in ``errors`` and counted in
            ``failure_count``, so the result shows exactly what landed and is
            resumable instead of discarding the completed batches (#2095).

        Raises:
            ConnectorAuthError: the session expired; on the Bulk path, raised
                for the whole call. (On the Composite path a mid-run auth
                failure instead marks the unsent rows failed in the returned
                UpsertResult; see Returns, #2095.)
            ConnectorRateLimitError: an API rate limit was hit; on the Bulk
                path, raised for the whole call. (Composite: unsent rows are
                returned as failures, as above.)
            ConnectorError: before any upsert request, a nested dict value is
                a missing pandas/numpy value, or a record holds an unsupported
                container, an invalid JSON key, a circular reference or
                nesting too deep to encode. Also an HTTP error on a Bulk job:
                a failed step of a Bulk job raises for the whole call. On the
                Composite path a mid-run HTTP or transport failure does not
                raise -- the batches already written are kept and the unsent
                rows are returned as failures (see Returns, #2095).

                No-resend rule (Bulk upload): the CSV upload (a PUT) is NOT
                retried after a transport error or 5xx, because the outcome is
                uncertain and a resend could duplicate data the job already
                accepted. Such a failure raises naming the open job, which is
                left open (a rerun opens a new job) -- check or close it
                (#1920, #2003).
        """
        if records.empty:
            self._log.warning("upsert_records(%s): empty DataFrame, nothing to upsert", object_type)
            return UpsertResult(success_count=0, failure_count=0, redact=self._redact_field)

        if force_bulk or len(records) > BULK_THRESHOLD:
            self._log.info(
                "upsert_records(%s): routing to Bulk API v2 (%d records)",
                object_type, len(records),
            )
            return self._bulk_upsert(
                object_type, records, match_field,
                progress_callback=progress_callback,
            )

        return self._composite_upsert_all(
            object_type, records, match_field,
            progress_callback=progress_callback,
        )

    def _composite_upsert_all(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
        *,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> UpsertResult:
        """Upsert via Composite API, batching in groups of 25."""
        from siege_utilities.connectors._protocol import UpsertError

        all_created: list[str] = []
        all_updated: list[str] = []
        all_errors: list[UpsertError] = []
        total_success = 0
        total_failure = 0
        total = len(records)

        record_dicts = [sanitize_record(row) for row in records.to_dict(orient="records")]
        batches = [
            record_dicts[i:i + self.COMPOSITE_BATCH_SIZE]
            for i in range(0, len(record_dicts), self.COMPOSITE_BATCH_SIZE)
        ]

        for batch_idx, batch in enumerate(batches):
            self._log.info(
                "upsert_records(%s): batch %d/%d (%d records)",
                object_type, batch_idx + 1, len(batches), len(batch),
            )
            try:
                result = self._composite_upsert(
                    object_type, batch, match_field,
                    base_index=batch_idx * self.COMPOSITE_BATCH_SIZE,
                )
            except ConnectorError as exc:
                # A mid-run failure (session expiry -> ConnectorAuthError, a 429
                # -> ConnectorRateLimitError, or a transport error exhausting
                # retries -> ConnectorError) must NOT discard the batches already
                # written in Salesforce (#2095 b). Keep the completed batches'
                # created/updated ids and per-record errors, and report every
                # row not sent -- the failing batch and all batches after it --
                # as failures in the RETURNED UpsertResult, so the caller sees
                # exactly what landed (success_count + ids) and what did not
                # (failure_count + errors) and can retry the unsent rows.
                #
                # Returning rather than attaching the partial to the raised
                # exception is deliberate: the connector's public-edge secret
                # boundary rebuilds a raised exception from a sanitized message
                # and never copies attributes back, so a partial could not ride
                # out on the exception (issue option b, "reported as failed in a
                # returned UpsertResult"). The synthetic error names only the
                # failure's class (a trusted constant), never an interpolated
                # value (R-1846).
                reason = (
                    f"batch not sent: upsert aborted by {type(exc).__name__} "
                    f"on batch {batch_idx + 1} of {len(batches)}"
                )
                index = batch_idx * self.COMPOSITE_BATCH_SIZE
                for unsent_batch in batches[batch_idx:]:
                    for _ in unsent_batch:
                        all_errors.append(UpsertError(record_index=index, message=reason))
                        total_failure += 1
                        index += 1
                self._log.warning(
                    "upsert_records(%s): batch %d/%d failed; %d earlier rows kept, "
                    "remaining rows reported as failed",
                    object_type, batch_idx + 1, len(batches), total_success,
                )
                break
            total_success += result.success_count
            total_failure += result.failure_count
            all_created.extend(result.created_ids)
            all_updated.extend(result.updated_ids)
            all_errors.extend(result.errors)

            if progress_callback:
                processed = min((batch_idx + 1) * self.COMPOSITE_BATCH_SIZE, total)
                progress_callback("processing", processed, total)

        self._log.info(
            "upsert_records(%s): %d succeeded, %d failed (total %d)",
            object_type, total_success, total_failure, total_success + total_failure,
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
    # Bulk API v2
    # ------------------------------------------------------------------

    def bulk_insert(
        self,
        object_type: str,
        records: pd.DataFrame,
        *,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> UpsertResult:
        """Insert records via Bulk API v2.

        Creates a Bulk API v2 ingest job, uploads CSV data, and polls
        for completion. Returns :class:`UpsertResult` with success/failure
        counts and failed record details.
        """
        return self._bulk_job(
            object_type, records,
            operation="insert",
            external_id_field=None,
            progress_callback=progress_callback,
        )

    def _bulk_upsert(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
        *,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> UpsertResult:
        """Upsert records via Bulk API v2."""
        return self._bulk_job(
            object_type, records,
            operation="upsert",
            external_id_field=match_field,
            progress_callback=progress_callback,
        )

    def _bulk_job(
        self,
        object_type: str,
        records: pd.DataFrame,
        *,
        operation: str,
        external_id_field: str | None,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> UpsertResult:
        """Execute a complete Bulk API v2 ingest job lifecycle."""
        csv_data = self._dataframe_to_csv(records)
        self._ensure_connected()
        total = len(records)

        job_id = self._bulk_create_job(object_type, operation, external_id_field)
        self._log.info("Bulk API %s job created: %s (%d records)", operation, self._redact_field(job_id), total)

        if progress_callback:
            progress_callback("uploading", 0, total)

        self._bulk_upload_data(job_id, csv_data)
        self._log.info("Bulk API job %s: CSV data uploaded (%d bytes)", self._redact_field(job_id), len(csv_data))

        self._bulk_close_job(job_id)

        if progress_callback:
            progress_callback("processing", 0, total)

        job_info = self._bulk_poll_job(job_id, total, progress_callback)
        result = self._bulk_collect_results(job_id, job_info)

        self._log.info(
            "Bulk API job %s complete: %d succeeded, %d failed",
            self._redact_field(job_id), result.success_count, result.failure_count,
        )
        return result

    def _bulk_create_job(
        self,
        object_type: str,
        operation: str,
        external_id_field: str | None,
    ) -> str:
        """Create a Bulk API v2 ingest job."""
        path = f"/services/data/{API_VERSION}/jobs/ingest"
        body: dict[str, Any] = {
            "object": object_type,
            "operation": operation,
            "contentType": "CSV",
            "lineEnding": "LF",
        }
        if external_id_field:
            body["externalIdFieldName"] = external_id_field

        data = self.request("POST", path, json_body=body)
        return data["id"]

    def _bulk_upload_data(self, job_id: str, csv_data: str) -> None:
        """Upload CSV data to an open Bulk API v2 job."""
        path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}/batches"
        self._ensure_connected()

        def send():
            return self._session.put(
                f"{self._instance_url}{path}",
                data=csv_data.encode("utf-8"),
                headers={
                    "Content-Type": "text/csv",
                    "Authorization": f"Bearer {self._access_token}",
                },
                timeout=self._timeout * 4,
            )

        # The upload is a PUT, but resending it after a timeout or 5xx could
        # repeat data the job already accepted, so those failures are not
        # resent (#1920). A 401 refresh or a 429 proves nothing was processed.
        #
        # Name the open job in every upload-failure path (#2003 S3-1): the
        # CHANGELOG tells callers to check or close the open job after a failed
        # upload, but the generic transfer error carried no job id (it was only
        # logged at INFO at job creation). Surface it in the error and at
        # WARNING. ``_redact_field`` only scrubs configured credential values,
        # so a job id passes through unchanged while staying credential-safe.
        try:
            resp = request_raw(
                self, "PUT", send, self.refresh_access_token if self._refresh_token else None,
                retry_uncertain=False,
            )
        except ConnectorError as exc:
            # Only the GENERIC "bulk transfer failed" ConnectorError is wrapped
            # to name the open job. Typed subclasses MUST propagate unchanged so
            # callers keep their type and attributes: ConnectorAuthError (401/
            # 403) and ConnectorRateLimitError (the 429 Retry-After cap, which
            # carries retry_after). A blanket wrap would erase those.
            if type(exc) is not ConnectorError:
                raise
            self._log.warning(
                "Bulk API job %s: CSV upload failed: %s",
                self._redact_field(job_id), exc,
            )
            # Redact the interpolated exception text per the R-1846 raise-
            # redaction contract; _redact_field passes non-credential text
            # through, so the job id and the diagnostic survive.
            raise ConnectorError(
                f"Bulk API CSV upload failed for job {self._redact_field(job_id)}: "
                f"{self._redact_field(str(exc))}"
            ) from exc
        if resp.status_code not in (200, 201):
            detail = self._safe_upstream_detail(resp.text)
            self._log.warning(
                "Bulk API job %s: CSV upload failed (HTTP %s)",
                self._redact_field(job_id), resp.status_code,
            )
            raise ConnectorError(
                f"Bulk API upload failed for job {self._redact_field(job_id)} "
                f"({resp.status_code})"
                + (f": {detail}" if detail else "")
            )

    def _bulk_close_job(self, job_id: str) -> None:
        """Close a Bulk API v2 job to begin processing."""
        path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}"
        self.request("PATCH", path, json_body={"state": "UploadComplete"})

    def _bulk_abort_job(self, job_id: str) -> None:
        """Abort a Bulk API v2 job (PATCH state=Aborted).

        Used on timeout so the server stops processing; without it a caller
        that retries would ingest every record a second time (#1438 item 5).
        Best-effort: an abort failure must not mask the original timeout.
        """
        path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}"
        try:
            self.request("PATCH", path, json_body={"state": "Aborted"})
            self._log.info("Bulk API job %s aborted after timeout", self._redact_field(job_id))
        except Exception as exc:  # pragma: no cover - diagnostic only
            self._log.warning(
                "Failed to abort Bulk API job %s after timeout: %s",
                self._redact_field(job_id), exc,
            )

    def _bulk_poll_job(
        self,
        job_id: str,
        total: int,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> dict[str, Any]:
        """Poll a Bulk API v2 job until completion or timeout."""
        path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}"
        start = time.monotonic()
        terminal_states = {"JobComplete", "Failed", "Aborted"}

        while True:
            elapsed = time.monotonic() - start
            if elapsed > self._bulk_timeout:
                # Abort the server-side job before raising so a retry does not
                # duplicate every record (#1438 item 5).
                self._bulk_abort_job(job_id)
                raise ConnectorError(
                    f"Bulk API job {self._redact_field(job_id)} timed out after "
                    f"{self._bulk_timeout}s"
                )

            job_info = self.request("GET", path)
            state = job_info.get("state", "Unknown")
            processed = job_info.get("numberRecordsProcessed", 0)
            failed = job_info.get("numberRecordsFailed", 0)

            self._log.info(
                "Bulk API job %s: state=%s, processed=%d, failed=%d (%.0fs elapsed)",
                self._redact_field(job_id), self._redact_field(state), processed, failed, elapsed,
            )

            if progress_callback:
                progress_callback(state, processed, total)

            if state in terminal_states:
                return job_info

            time.sleep(BULK_POLL_INTERVAL)

    def _bulk_collect_results(
        self, job_id: str, job_info: dict[str, Any]
    ) -> UpsertResult:
        """Collect success and failure results from a completed Bulk job."""
        from siege_utilities.connectors._protocol import UpsertError

        state = job_info.get("state", "Unknown")
        if state in ("Failed", "Aborted"):
            error_msg = job_info.get("errorMessage")
            detail = self._safe_upstream_detail(error_msg) if error_msg else None
            raise ConnectorError(
                f"Bulk API job {self._redact_field(job_id)} {self._redact_field(state)}"
                + (f": {detail}" if detail else "")
            )

        processed = job_info.get("numberRecordsProcessed", 0)
        failed = job_info.get("numberRecordsFailed", 0)
        succeeded = processed - failed

        errors: list[UpsertError] = []
        created_ids: list[str] = []
        updated_ids: list[str] = []

        if succeeded > 0:
            success_path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}/successfulResults"
            success_data = self._bulk_get_csv_results(success_path)
            for row in success_data:
                rec_id = row.get("sf__Id", "")
                if row.get("sf__Created", "").lower() == "true":
                    created_ids.append(rec_id)
                else:
                    updated_ids.append(rec_id)
            if len(success_data) != succeeded or not all(created_ids + updated_ids):
                raise ConnectorError("Bulk API success results are missing record IDs")

        if failed > 0:
            fail_path = f"/services/data/{API_VERSION}/jobs/ingest/{job_id}/failedResults"
            fail_data = self._bulk_get_csv_results(fail_path)
            for i, row in enumerate(fail_data):
                sf_error = row.get("sf__Error", "Unknown error")
                # sf__Error is "<STATUSCODE>:<human message>". Carry the status
                # code in `code` and the full text in `message`, instead of
                # duplicating the whole string into both (#1438 item 2). Note:
                # record_index is the position within the failedResults CSV, not
                # the input DataFrame row — Bulk API v2 does not echo the input
                # row number (see issue assumption), so callers needing exact
                # input rows should carry a unique external-id column.
                # The prefix before the first ':' is the Salesforce status code
                # ("DUPLICATE_VALUE:..."); a malformed/colonless value yields the
                # whole string (still redacted). Either way `code` no longer just
                # duplicates the full `message`.
                status_code = sf_error.split(":", 1)[0].strip()
                errors.append(UpsertError(
                    record_index=i,
                    message=self._redact_field(sf_error),
                    code=self._redact_field(status_code) if status_code else None,
                ))
            if len(fail_data) != failed:
                raise ConnectorError("Bulk API failure results are missing records")

        return UpsertResult(
            success_count=succeeded,
            failure_count=failed,
            created_ids=created_ids,
            updated_ids=updated_ids,
            errors=errors,
            redact=self._redact_field,
        )

    def _bulk_get_csv_results(self, path: str) -> list[dict[str, str]]:
        """Retrieve CSV results from a Bulk API v2 job endpoint."""
        self._ensure_connected()

        def send():
            return self._session.get(
                f"{self._instance_url}{path}",
                headers={
                    "Accept": "text/csv",
                    "Authorization": f"Bearer {self._access_token}",
                },
                timeout=self._timeout * 2,
            )

        resp = request_raw(self, "GET", send, self.refresh_access_token if self._refresh_token else None)
        if resp.status_code != 200:
            detail = self._safe_upstream_detail(resp.text)
            raise ConnectorError(
                f"Bulk API results retrieval failed ({resp.status_code})"
                + (f": {detail}" if detail else "")
            )
        reader = csv.DictReader(io.StringIO(resp.text))
        return list(reader)

    @staticmethod
    def _dataframe_to_csv(df: pd.DataFrame) -> str:
        """Convert a DataFrame to CSV string for Bulk API upload.

        Nested dict/list values are serialized into their cell as JSON text
        (``json.dumps(..., allow_nan=False)``), matching the values the
        Composite path sends, so a nested value reaches Salesforce as JSON
        (``null``, not the Python text ``None``) regardless of row count or
        path (#2120). ``sanitize_record`` has already made every surviving
        container strictly JSON-encodable (NaN/NaT normalized, non-JSON scalar
        leaves stringified), so this serialization never raises. Plain scalars
        keep their ``csv`` text form.
        """
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=df.columns, lineterminator="\n")
        writer.writeheader()
        # Missing fields become empty CSV cells; avoid DataFrame reconstruction,
        # which could coerce the sanitized ISO strings back into Timestamps.
        for row in df.to_dict(orient="records"):
            sanitized = sanitize_record(row)
            writer.writerow({
                key: json.dumps(value, allow_nan=False)
                if isinstance(value, (dict, list)) else value
                for key, value in sanitized.items()
            })
        return buf.getvalue()

    def _composite_upsert(
        self,
        object_type: str,
        records: list[dict[str, Any]],
        match_field: str,
        *,
        base_index: int = 0,
    ) -> UpsertResult:
        """Execute a single Composite SObject Collections upsert batch."""
        from siege_utilities.connectors._protocol import UpsertError

        # object_type and match_field are interpolated into the REST path, so
        # validate them as identifiers before building it. The SOQL builder
        # validates on the read path, but this write sink did not (#2228, the
        # #1699 sub-item b sink; sibling #2227 did the same for Dynamics).
        _validate_identifier(object_type)
        _validate_identifier(match_field)
        path = (
            f"/services/data/{API_VERSION}/composite/sobjects"
            f"/{object_type}/{match_field}"
        )
        for rec in records:
            rec["attributes"] = {"type": object_type}

        try:
            resp = self.request("PATCH", path, json_body={"allOrNone": False, "records": records})
        except ConnectorError:
            raise

        if not isinstance(resp, list):
            resp_list = resp.get("results", [resp]) if isinstance(resp, dict) else [resp]
        else:
            resp_list = resp

        created: list[str] = []
        updated: list[str] = []
        errors: list[UpsertError] = []
        success_count = 0
        failure_count = 0

        for i, result in enumerate(resp_list):
            if isinstance(result, dict) and result.get("success"):
                record_id = result.get("id", "")
                if result.get("created"):
                    created.append(record_id)
                else:
                    updated.append(record_id)
                success_count += 1
            else:
                failure_count += 1
                err_list = result.get("errors", []) if isinstance(result, dict) else []
                for err in err_list:
                    field = err.get("fields", [None])[0] if err.get("fields") else None
                    code = err.get("statusCode")
                    errors.append(UpsertError(
                        record_index=base_index + i,
                        message=self._redact_field(err.get("message", "Unknown error")),
                        field=self._redact_field(field) if field is not None else None,
                        code=self._redact_field(code) if code is not None else None,
                    ))
                if not err_list:
                    errors.append(UpsertError(
                        record_index=base_index + i,
                        message="Record failed without error details",
                    ))

        return UpsertResult(
            success_count=success_count,
            failure_count=failure_count,
            created_ids=created,
            updated_ids=updated,
            errors=errors,
            redact=self._redact_field,
        )

    # ------------------------------------------------------------------
    # SOQL query building
    # ------------------------------------------------------------------

    def _build_soql(
        self,
        object_type: str,
        *,
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> str:
        """Build a SOQL SELECT query from Python arguments."""
        _validate_identifier(object_type)
        selected = fields or DEFAULT_FIELDS.get(object_type, ["Id"])
        field_clause = ", ".join(_validate_identifier(field, allow_dotted=True) for field in selected)
        query = f"SELECT {field_clause} FROM {object_type}"

        if filters:
            where_parts: list[str] = []
            for key, value in filters.items():
                where_parts.append(self._soql_condition(key, value))
            query += " WHERE " + " AND ".join(where_parts)

        if limit is not None:
            query += f" LIMIT {int(limit)}"

        return query

    @staticmethod
    def _soql_condition(field: str, value: Any) -> str:
        """Translate a single key-value filter into a SOQL condition.

        Dates and datetimes are unquoted SOQL literals, also inside a list
        (see :func:`_soql_temporal`); NaN and infinity raise ``ValueError``.
        """
        _validate_identifier(field, allow_dotted=True)
        if value is None:
            return f"{field} = null"
        if isinstance(value, bool):
            return f"{field} = {'true' if value else 'false'}"
        if isinstance(value, (int, float)):
            return f"{field} = {_soql_number(value)}"
        if isinstance(value, list):
            if not value:
                return f"{field} = null"
            items = []
            for v in value:
                if isinstance(v, float):
                    _soql_number(v)  # reject NaN and infinity
                temporal = _soql_temporal(v)
                items.append(
                    temporal if temporal is not None
                    else f"'{SalesforceConnector._soql_escape(str(v))}'"
                )
            return f"{field} IN ({', '.join(items)})"
        temporal = _soql_temporal(value)
        if temporal is not None:
            return f"{field} = {temporal}"
        escaped_str = SalesforceConnector._soql_escape(str(value))
        return f"{field} = '{escaped_str}'"

    @staticmethod
    def _soql_escape(value: str) -> str:
        """Escape single quotes for SOQL string literals."""
        return value.replace("\\", "\\\\").replace("'", "\\'")

    # ------------------------------------------------------------------
    # Query execution with pagination
    # ------------------------------------------------------------------

    def _query_all(self, soql: str) -> list[dict[str, Any]]:
        """Execute a SOQL query and follow pagination to completion."""
        self._ensure_connected()
        path = f"/services/data/{API_VERSION}/query"
        data = self.request("GET", path, params={"q": soql})
        all_records: list[dict[str, Any]] = data.get("records", [])
        total = data.get("totalSize", len(all_records))
        self._log.info("SOQL query returned %d total records (first page: %d)", total, len(all_records))

        while data.get("nextRecordsUrl"):
            next_path = data["nextRecordsUrl"]
            data = self.request("GET", next_path)
            page_records = data.get("records", [])
            all_records.extend(page_records)
            self._log.info("Fetched page: %d records (total so far: %d)", len(page_records), len(all_records))

        return all_records

    @staticmethod
    def _resolve_field(record: dict[str, Any], field: str) -> Any:
        """Resolve a dotted path, preferring exact keys before case-insensitive matches.

        Missing fields and null or non-dict intermediate values return ``None``.
        """
        value: Any = record
        for segment in field.split("."):
            if not isinstance(value, dict):
                return None
            if segment in value:
                value = value[segment]
            else:
                folded_segment = segment.casefold()
                value = next(
                    (item for key, item in value.items() if key.casefold() == folded_segment),
                    None,
                )
        return value

    @staticmethod
    def _clean_records(
        records: list[dict[str, Any]],
        fields: list[str],
    ) -> list[dict[str, Any]]:
        """Resolve requested fields while preserving the caller's column labels."""
        cleaned: list[dict[str, Any]] = []
        for rec in records:
            row = {field: SalesforceConnector._resolve_field(rec, field) for field in fields}
            cleaned.append(row)
        return cleaned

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

    def _authenticate_password(self) -> None:
        """Username-Password Flow."""
        token_url = f"{self._login_url}/services/oauth2/token"
        payload = {
            "grant_type": "password",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "username": self._username,
            "password": f"{self._password}{self._security_token}",
        }
        self._exchange_token(token_url, payload)
        self._log.info(
            "Authenticated via Username-Password Flow as %s (instance: %s)",
            self._username, self._redact_field(self._instance_url),
        )

    def _exchange_token(self, token_url: str, payload: dict[str, str]) -> None:
        """Exchange credentials for an access token."""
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
            # A JSON body that is not an object (list, string, number) has no
            # error fields; use the raw text, as HubSpot and Zoho do.
            raw = (
                body.get("error_description", body.get("error", resp.text))
                if isinstance(body, dict) else resp.text
            )
            detail = self._safe_upstream_detail(raw)
            raise ConnectorAuthError(
                f"Salesforce auth failed ({resp.status_code})"
                + (f": {detail}" if detail else "")
            )

        data = resp.json()
        self._access_token = data["access_token"]
        self._refresh_token = data.get("refresh_token", self._refresh_token)
        self._instance_url = data["instance_url"]
        self._session.headers["Authorization"] = f"Bearer {self._access_token}"
        self._authenticated = True

        # Salesforce does not supply an access-token lifetime. issued_at is
        # not an expiry; keep it unknown and renew when the API returns 401.
        self._token_expires_at = None

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request to the Salesforce REST API.

        Args:
            method: HTTP method (GET, POST, PATCH, DELETE).
            path: API path relative to instance URL
                (e.g., ``/services/data/v60.0/sobjects/Contact``).
            params: Query parameters.
            json_body: JSON request body.

        Returns:
            Parsed JSON response.
        """
        self._ensure_connected()
        url = f"{self._instance_url}{path}"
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
                    url = f"{self._instance_url}{path}"
            except requests.exceptions.InvalidJSONError as exc:
                encoding_failure = type(exc).__name__
            except requests.exceptions.RequestException as exc:
                last_failure = type(exc).__name__
                self._log.warning(
                    "Salesforce request attempt %d/%d failed: %s",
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
                    f"Salesforce JSON encoding failed: {encoding_failure}"
                ) from requests.exceptions.InvalidJSONError(encoding_failure)

            if resp.status_code in (401, 403):
                detail = self._extract_error(resp)
                raise ConnectorAuthError(
                    f"Salesforce {resp.status_code}" + (f": {detail}" if detail else "")
                )

            if resp.status_code == 429:
                error = rate_limit_error(
                    resp.headers,
                    f"Salesforce rate limit hit on {method} {self._redact_field(path)}.",
                    backoff_wait(self._retry_backoff, attempt, max_retry_wait),
                    max_retry_wait=max_retry_wait,
                )
                if attempt < attempts:
                    continue
                raise error

            if resp.status_code == 404:
                raise ConnectorNotFoundError(
                    f"Salesforce resource not found: {self._redact_field(path)}"
                )

            if 500 <= resp.status_code < 600:
                last_failure = f"HTTP {resp.status_code}"
                self._log.warning(
                    "Salesforce %s %s 5xx %d attempt %d/%d",
                    method, self._redact_field(path), resp.status_code, attempt, attempts,
                )
                if attempt < attempts:
                    time.sleep(backoff_wait(self._retry_backoff, attempt, max_retry_wait))
                continue

            if resp.status_code == 204:
                return {}

            if not (200 <= resp.status_code < 300):
                detail = self._extract_error(resp)
                error = ConnectorError(
                    f"Salesforce {resp.status_code}" + (f": {detail}" if detail else "")
                )
                # Validated numeric status so the redaction boundary's trusted
                # constant keeps it under a short credential (#1846 R-1846-6).
                error.status_code = resp.status_code
                raise error

            try:
                return resp.json()
            except ValueError as exc:
                decoding_failure = type(exc).__name__
            raise ConnectorError(f"Salesforce returned non-JSON: {decoding_failure}")

        raise ConnectorError(
            f"Salesforce request failed after {attempts} "
            f"attempts: {last_failure}"
        )

    def _raw_error_detail(self, body: object, resp: requests.Response) -> object:
        """Salesforce returns a LIST of error objects; take the first message.

        Overrides only the body→text navigation; the shared
        _SecretRedactionMixin._extract_error funnels the result through
        _safe_upstream_detail, so value redaction and D3/D4 fail-closed
        behaviour are identical to the other connectors (#1846, #2267).
        """
        if isinstance(body, list) and body:
            return body[0].get("message", str(body))
        if isinstance(body, dict):
            return body.get("message", body.get("error", resp.text))
        return resp.text
