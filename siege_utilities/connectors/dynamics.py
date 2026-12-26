"""
Microsoft Dynamics 365 CRM connector — MSAL/OAuth + Dataverse Web API.

Supports app-only (client credentials) and delegated (user) auth via
MSAL. Reads/writes Dynamics 365 entities through the Dataverse Web API
with OData query syntax and FetchXML support.

Auth depends on ``msal`` (Microsoft Authentication Library). HTTP
requests use ``requests`` for consistency with other connectors.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from urllib.parse import quote, urlparse

import pandas as pd

try:
    import requests

    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover
    REQUESTS_AVAILABLE = False

try:
    import msal

    MSAL_AVAILABLE = True
except ImportError:
    MSAL_AVAILABLE = False

from siege_utilities.connectors._retry import (
    backoff_wait, rate_limit_error, retry_attempts, validate_wait_settings,
)
from siege_utilities.connectors._http import RefreshOn401, request_raw
from siege_utilities.connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorRateLimitError,
    UpsertResult,
    _SecretRedactionMixin,
    sanitize_record,
)
from siege_utilities.connectors._query_utils import _validate_identifier, _validate_record_id


DEFAULT_TIMEOUT = 30
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 2.0
# Microsoft Entra public-cloud login host; see DynamicsConnector(authority=).
DEFAULT_AUTHORITY = "https://login.microsoftonline.com"
TOKEN_REFRESH_MARGIN = timedelta(seconds=60)
BATCH_SIZE = 1000
FORMATTED_VALUE_ANNOTATION = "OData.Community.Display.V1.FormattedValue"

STANDARD_ENTITIES: dict[str, str] = {
    "contacts": "contacts",
    "accounts": "accounts",
    "opportunities": "opportunities",
    "leads": "leads",
    "tasks": "tasks",
    "appointments": "appointments",
    "incidents": "incidents",
}

DEFAULT_COLUMNS: dict[str, list[str]] = {
    "contacts": [
        "contactid", "firstname", "lastname", "emailaddress1",
        "telephone1", "jobtitle", "_parentcustomerid_value",
        "address1_line1", "address1_city", "address1_stateorprovince",
        "address1_postalcode", "address1_country",
        "createdon", "modifiedon",
    ],
    "accounts": [
        "accountid", "name", "industrycode", "websiteurl",
        "revenue", "numberofemployees",
        "address1_line1", "address1_city", "address1_stateorprovince",
        "address1_postalcode", "address1_country",
        "telephone1", "createdon", "modifiedon",
    ],
    "opportunities": [
        "opportunityid", "name", "_parentaccountid_value",
        "stepname", "estimatedvalue", "estimatedclosedate",
        "closeprobability", "_ownerid_value",
        "createdon", "modifiedon",
    ],
    "leads": [
        "leadid", "firstname", "lastname", "emailaddress1",
        "telephone1", "companyname", "jobtitle",
        "leadqualitycode", "leadsourcecode",
        "address1_line1", "address1_city", "address1_stateorprovince",
        "address1_postalcode", "address1_country",
        "createdon", "modifiedon",
    ],
}

__all__ = ["DynamicsConnector"]


def _odata_string_literal(value: Any) -> str:
    """Quote an OData v4 string literal, doubling embedded single quotes."""
    return "'" + str(value).replace("'", "''") + "'"


class DynamicsConnector(_SecretRedactionMixin):
    """Microsoft Dynamics 365 connector implementing ConnectorProtocol.

    Usage (App-Only / Client Credentials)::

        d365 = DynamicsConnector(
            environment_url="https://myorg.crm.dynamics.com",
            tenant_id=os.environ["AZURE_TENANT_ID"],
            client_id=os.environ["AZURE_CLIENT_ID"],
            client_secret=os.environ["AZURE_CLIENT_SECRET"],
        )
        d365.authenticate()
        contacts = d365.get_objects("contacts")

    Usage (Delegated / User Auth)::

        d365 = DynamicsConnector(
            environment_url="https://myorg.crm.dynamics.com",
            tenant_id=os.environ["AZURE_TENANT_ID"],
            client_id=os.environ["AZURE_CLIENT_ID"],
            username=os.environ["DYNAMICS_USERNAME"],
            password=os.environ["DYNAMICS_PASSWORD"],
        )
        d365.authenticate()
    """

    def __init__(
        self,
        *,
        environment_url: str,
        tenant_id: str,
        client_id: str,
        client_secret: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        max_retry_wait: float = 900.0,
        authority: str = DEFAULT_AUTHORITY,
    ) -> None:
        """Create a connector for one Dynamics 365 environment.

        Args:
            authority: Microsoft Entra login host for the tenant's cloud,
                without the tenant (#1440). The default is the public cloud,
                ``https://login.microsoftonline.com``. Sovereign clouds use
                their own host, for example ``https://login.microsoftonline.us``
                (US Government) or ``https://login.partner.microsoftonline.cn``
                (China operated by 21Vianet), per Microsoft's national-cloud
                documentation; tokens from one cloud do not work in another.
                Must be an ``https`` origin with no path.

        Raises:
            ImportError: ``requests`` or ``msal`` is not installed.
            ValueError: A required argument is missing, or ``authority`` is
                not an ``https`` origin.
        """
        if not REQUESTS_AVAILABLE:  # pragma: no cover
            raise ImportError("DynamicsConnector requires `requests`. Install via `pip install 'siege-utilities[crm]'`.")
        if not MSAL_AVAILABLE:
            raise ImportError(
                "DynamicsConnector requires `msal`. "
                "Install via `pip install 'siege-utilities[crm]'`."
            )
        if not environment_url or not tenant_id or not client_id:
            raise ValueError("environment_url, tenant_id, and client_id are required.")

        self._environment_url = environment_url.rstrip("/")
        self._tenant_id = tenant_id
        self._client_id = client_id
        self._client_secret = client_secret
        self._username = username
        self._password = password
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        validate_wait_settings(retry_backoff, max_retry_wait)
        self._retry_backoff = retry_backoff
        self._max_retry_wait = max_retry_wait

        self._access_token: str | None = None
        self._token_expires_at: datetime | None = None
        self._authenticated = False

        parsed_authority = urlparse(authority.strip() if isinstance(authority, str) else "")
        if (
            parsed_authority.scheme != "https"
            or not parsed_authority.hostname
            or parsed_authority.path not in ("", "/")
            or parsed_authority.query
            or parsed_authority.fragment
            or parsed_authority.username is not None
        ):
            raise ValueError(
                "authority must be an https origin such as "
                "'https://login.microsoftonline.us' (no path or tenant)"
            )
        self._authority_host = f"https://{parsed_authority.netloc.lower()}"
        authority = f"{self._authority_host}/{tenant_id}"
        if client_secret:
            self._msal_app = msal.ConfidentialClientApplication(
                client_id,
                authority=authority,
                client_credential=client_secret,
            )
        else:
            self._msal_app = msal.PublicClientApplication(
                client_id,
                authority=authority,
            )

        self._scope = [f"{self._environment_url}/.default"]

        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
            "Prefer": f'odata.include-annotations="{FORMATTED_VALUE_ANNOTATION}"',
            "User-Agent": "siege_utilities/DynamicsConnector",
        })
        self._log.info("DynamicsConnector initialised (env: %s)", self._environment_url)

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
        return "dynamics365"

    def authenticate(self) -> None:
        """Authenticate via MSAL using the best available method."""
        if self._client_secret:
            self._auth_client_credentials()
        elif self._username and self._password:
            self._auth_username_password()
        else:
            raise ConnectorAuthError(
                "Provide client_secret for app-only auth, or "
                "username + password for delegated auth."
            )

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
        # acquire_token_for_client may reuse a cached token rejected by the
        # API. Evict it so renewal obtains a fresh token from the authority.
        if self._client_secret:
            self._msal_app.remove_tokens_for_client()
        self.authenticate()

    # ------------------------------------------------------------------
    # ConnectorProtocol — read operations
    # ------------------------------------------------------------------

    def list_object_types(self) -> list[str]:
        """Available Dynamics 365 entity types."""
        self._ensure_connected()
        data = self.request("GET", "/api/data/v9.2/EntityDefinitions",
                            params={"$select": "LogicalName", "$filter": "IsValidForAdvancedFind eq true"})
        entities = data.get("value", [])
        return sorted(e["LogicalName"] for e in entities)

    def get_objects(
        self,
        object_type: str,
        *,
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Fetch records via OData query.

        Requests formatted values and retains their annotation columns,
        including industry labels, on every page.

        Args:
            object_type: Dataverse entity set name (``"contacts"``, etc.).
            fields: Columns ($select). ``None`` for defaults.
            filters: Key-value pairs translated to OData $filter.
            limit: Maximum records ($top). ``None`` for all; zero returns no rows.

        Returns:
            One row per record. Besides the selected columns, the frame keeps
            any formatted-value annotation Dynamics returns, as an extra column
            named ``<field>@OData.Community.Display.V1.FormattedValue`` (for
            example the industry label beside ``industrycode``). Drop those
            columns if only raw values are wanted.
        """
        # Validate the identifiers that reach the OData URL/query. STANDARD_ENTITIES
        # values are safe, but an unmapped object_type falls through raw, and the
        # $select columns come from the caller — both are interpolated into the
        # request, so they must be real identifiers, not expressions/clauses
        # (#1699 / #2227). OData navigation allows dotted $select components.
        entity_set = _validate_identifier(STANDARD_ENTITIES.get(object_type, object_type))
        columns = fields or DEFAULT_COLUMNS.get(entity_set, [])
        columns = [_validate_identifier(c, allow_dotted=True) for c in columns]
        if limit == 0:
            return pd.DataFrame(columns=columns)

        params: dict[str, Any] = {}
        if columns:
            params["$select"] = ",".join(columns)
        if filters:
            params["$filter"] = self._build_odata_filter(filters)
        if limit is not None:
            params["$top"] = limit

        return self._query_all_odata(entity_set, params, columns)

    def fetch_xml(self, entity: str, fetch_xml: str) -> pd.DataFrame:
        """Execute FetchXML and follow paging cookies until all rows are read.

        Raises ConnectorError if more rows are advertised without a usable
        paging cookie, rather than returning a partial result.
        """
        import urllib.parse
        import xml.etree.ElementTree as ET
        from siege_utilities.core._xml_safety import parse_xml_no_dtd

        self._ensure_connected()
        root = parse_xml_no_dtd(fetch_xml)
        page = int(root.get("page", "1"))
        root.set("page", str(page))
        records = []
        seen_cookies = set()
        annotations = ",".join([
            FORMATTED_VALUE_ANNOTATION,
            "Microsoft.Dynamics.CRM.fetchxmlpagingcookie",
            "Microsoft.Dynamics.CRM.morerecords",
        ])
        while True:
            encoded = urllib.parse.quote(ET.tostring(root, encoding="unicode"))
            path = f"/api/data/v9.2/{entity}?fetchXml={encoded}"
            data = self.request("GET", path, headers={
                "Prefer": f'odata.include-annotations="{annotations}"',
            })
            records.extend(data.get("value", []))
            cookie = data.get("@Microsoft.Dynamics.CRM.fetchxmlpagingcookie")
            if not data.get("@Microsoft.Dynamics.CRM.morerecords", bool(cookie)):
                break
            if not cookie or cookie in seen_cookies:
                raise ConnectorError("Dynamics FetchXML has more records but no new paging cookie.")
            seen_cookies.add(cookie)
            try:
                wrapper = parse_xml_no_dtd(cookie)
                next_page = int(wrapper.get("pagenumber", str(page + 1)))
                encoded_cookie = wrapper.get("pagingcookie")
                if encoded_cookie is not None:
                    cookie = urllib.parse.unquote(urllib.parse.unquote(encoded_cookie))
                elif wrapper.get("page") is None:
                    raise ValueError("Missing paging cookie value")
                if parse_xml_no_dtd(cookie).tag != "cookie" or next_page <= page:
                    raise ValueError("Invalid cookie or page")
            except (ET.ParseError, ValueError) as exc:
                raise ConnectorError("Dynamics FetchXML returned an invalid paging cookie.") from exc
            root.set("paging-cookie", cookie)
            root.set("page", str(next_page))
            page = next_page
        if not records:
            self._log.warning("FetchXML query returned 0 records")
            return pd.DataFrame()
        return pd.DataFrame(records)

    # ------------------------------------------------------------------
    # CRM model mapping helpers
    # ------------------------------------------------------------------

    def to_crm_contacts(self, df: pd.DataFrame) -> list:
        from siege_utilities.connectors._models import CRMAddress, CRMContact, _normalize_crm_record

        results: list[CRMContact] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            address = CRMAddress(
                street=r.get("address1_line1"),
                city=r.get("address1_city"),
                state=r.get("address1_stateorprovince"),
                postal_code=r.get("address1_postalcode"),
                country=r.get("address1_country"),
            )
            extra_keys = set(r.keys()) - {
                "contactid", "firstname", "lastname", "emailaddress1",
                "telephone1", "jobtitle", "_parentcustomerid_value",
                "address1_line1", "address1_city", "address1_stateorprovince",
                "address1_postalcode", "address1_country",
            }
            results.append(CRMContact(
                id=str(r.get("contactid", "")),
                first_name=r.get("firstname"),
                last_name=r.get("lastname"),
                email=r.get("emailaddress1"),
                phone=r.get("telephone1"),
                title=r.get("jobtitle"),
                account_id=r.get("_parentcustomerid_value"),
                address=address,
                source_system="dynamics365",
                source_id=str(r.get("contactid", "")),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    def to_crm_accounts(self, df: pd.DataFrame) -> list:
        """Map accounts using the formatted industry label when available.

        Without a label, industry is the option-set code as a string, not a
        label. Missing names use an empty string.
        """
        from siege_utilities.connectors._models import CRMAccount, CRMAddress, _normalize_crm_record
        from decimal import Decimal

        results: list[CRMAccount] = []
        industry_label_field = f"industrycode@{FORMATTED_VALUE_ANNOTATION}"
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            address = CRMAddress(
                street=r.get("address1_line1"),
                city=r.get("address1_city"),
                state=r.get("address1_stateorprovince"),
                postal_code=r.get("address1_postalcode"),
                country=r.get("address1_country"),
            )
            revenue = r.get("revenue")
            employees = r.get("numberofemployees")
            industry = r.get(industry_label_field)
            if not industry and r.get("industrycode") is not None:
                industry = str(r["industrycode"])
            extra_keys = set(r.keys()) - {
                "accountid", "name", "industrycode", "websiteurl",
                industry_label_field,
                "revenue", "numberofemployees", "address1_line1",
                "address1_city", "address1_stateorprovince",
                "address1_postalcode", "address1_country",
            }
            results.append(CRMAccount(
                id=str(r.get("accountid", "")),
                name=r.get("name") or "",
                industry=industry,
                website=r.get("websiteurl"),
                revenue=Decimal(str(revenue)) if revenue is not None else None,
                employee_count=int(employees) if employees is not None else None,
                address=address,
                source_system="dynamics365",
                source_id=str(r.get("accountid", "")),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    def to_crm_opportunities(self, df: pd.DataFrame) -> list:
        """Map opportunities, retaining Dataverse's 0-100 probability scale.

        Missing names use an empty string.
        """
        from siege_utilities.connectors._models import CRMOpportunity, _normalize_crm_record
        from datetime import date as date_type
        from decimal import Decimal

        results: list[CRMOpportunity] = []
        for _, row in df.iterrows():
            r = _normalize_crm_record(row.to_dict())
            amount = r.get("estimatedvalue")
            close_raw = r.get("estimatedclosedate")
            close_date = None
            if close_raw:
                if isinstance(close_raw, str):
                    close_date = date_type.fromisoformat(close_raw[:10])
                elif isinstance(close_raw, date_type):
                    close_date = close_raw

            probability = r.get("closeprobability")
            extra_keys = set(r.keys()) - {
                "opportunityid", "name", "_parentaccountid_value",
                "stepname", "estimatedvalue", "estimatedclosedate",
                "closeprobability", "_ownerid_value",
            }
            results.append(CRMOpportunity(
                id=str(r.get("opportunityid", "")),
                name=r.get("name") or "",
                account_id=r.get("_parentaccountid_value"),
                stage=r.get("stepname"),
                amount=Decimal(str(amount)) if amount is not None else None,
                close_date=close_date,
                probability=float(probability) if probability is not None else None,
                owner_id=r.get("_ownerid_value"),
                source_system="dynamics365",
                source_id=str(r.get("opportunityid", "")),
                metadata={k: r[k] for k in extra_keys if r.get(k) is not None},
            ))
        return results

    # ------------------------------------------------------------------
    # ConnectorProtocol — write operations
    # ------------------------------------------------------------------

    def create_record(
        self, object_type: str, data: dict[str, Any]
    ) -> str:
        """Create a record from *data* in the *object_type* entity set.

        Return its ID from OData-EntityId, an edit link, or a body attribute.
        Raise ConnectorError if the response does not identify the new record.
        """
        # entity_set is interpolated into the REST path; an unmapped object_type
        # is passed through raw, so validate the resolved value before building
        # the path, as the $batch upsert write sink does (#2227).
        entity_set = _validate_identifier(STANDARD_ENTITIES.get(object_type, object_type))
        path = f"/api/data/v9.2/{entity_set}"
        resp = self.request("POST", path, json_body=data)
        record_id = ""
        for link_key in ("OData-EntityId", "@odata.editLink"):
            odata_id = resp.get(link_key) or ""
            _, separator, key = odata_id.rpartition("(")
            if separator and key.endswith(")"):
                record_id = key[:-1]
                if record_id:
                    break
        if not record_id:
            id_attribute = {
                "contacts": "contactid",
                "accounts": "accountid",
                "opportunities": "opportunityid",
                "leads": "leadid",
                "tasks": "activityid",
                "appointments": "activityid",
                "incidents": "incidentid",
            }.get(object_type, f"{object_type.removesuffix('s')}id")
            record_id = resp.get(id_attribute, "")
        if not record_id:
            raise ConnectorError(
                f"Dynamics create {self._redact_field(entity_set)} succeeded but returned no record id."
            )
        self._log.info("Created %s record: %s", self._redact_field(entity_set), self._redact_field(record_id))
        return record_id

    def update_record(
        self, object_type: str, record_id: str, data: dict[str, Any]
    ) -> bool:
        # entity_set and record_id are interpolated into the REST path; an
        # unmapped object_type is passed through raw, so validate both before
        # building the path, as the $batch upsert write sink does (#2227).
        entity_set = _validate_identifier(STANDARD_ENTITIES.get(object_type, object_type))
        _validate_record_id(record_id)
        path = f"/api/data/v9.2/{entity_set}({record_id})"
        self.request("PATCH", path, json_body=data)
        self._log.info("Updated %s record: %s", entity_set, self._redact_field(record_id))
        return True

    def upsert_records(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
    ) -> UpsertResult:
        """Batch upsert via $batch endpoint (up to 1000 per request).

        Missing values: each row is sanitized before sending, and each
        record's body is encoded as strict JSON. A top-level ``None``, NaN,
        NaT or ``pd.NA`` is omitted from that record, so the upsert does not
        send the column and does not clear it. To send a null, use
        ``update_record(object_type, record_id, {"column": None})``; whether
        that clears the column depends on the column. Pandas dtype coercion
        can turn a ``None`` into NaN before sanitizing. Inside a nested dict,
        an explicit ``None`` is sent as JSON null, and a NaN, NaT or ``pd.NA``
        raises :class:`ConnectorError` before any upsert request. Missing list
        items are sent as null in place. Dates and timestamps are sent as ISO
        8601 strings and numpy scalars as native Python values.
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

        if records.empty:
            self._log.warning("upsert_records(%s): empty DataFrame", object_type)
            return UpsertResult(success_count=0, failure_count=0, redact=self._redact_field)

        entity_set = STANDARD_ENTITIES.get(object_type, object_type)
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
            try:
                result = self._batch_upsert(
                    entity_set, batch, match_field,
                    base_index=batch_idx * BATCH_SIZE,
                )
            except (ConnectorAuthError, ConnectorRateLimitError):
                # Authentication and rate limits stop the whole upsert (#1417).
                raise
            except ConnectorError as exc:
                # A transport or server failure on one $batch request fails only
                # that batch's records; completed batches still count, matching
                # HubSpot and Zoho (#1920).
                self._log.warning(
                    "upsert_records(%s): batch %d/%d failed: %s",
                    object_type, batch_idx + 1, len(batches), type(exc).__name__,
                )
                # _batch_upsert calls request_raw directly, so this exception
                # never crossed the public-edge redaction boundary; redact the
                # configured credentials in every encoding before it becomes
                # returned data (#1920).
                detail = self._redact_field(str(exc))
                all_errors.extend(
                    UpsertError(
                        record_index=batch_idx * BATCH_SIZE + i,
                        message=f"Dynamics batch failed: {detail}",
                    )
                    for i in range(len(batch))
                )
                total_failure += len(batch)
                continue
            total_success += result.success_count
            total_failure += result.failure_count
            all_created.extend(result.created_ids)
            all_updated.extend(result.updated_ids)
            all_errors.extend(result.errors)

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

    def _batch_upsert(
        self,
        entity_set: str,
        records: list[dict[str, Any]],
        match_field: str,
        *,
        base_index: int = 0,
    ) -> UpsertResult:
        """Execute a $batch request with individual upserts."""
        from siege_utilities.connectors._protocol import UpsertError

        _validate_identifier(entity_set)
        _validate_identifier(match_field)
        self._ensure_connected()
        batch_id = str(uuid.uuid4())
        changeset_id = str(uuid.uuid4())
        boundary = f"batch_{batch_id}"
        changeset_boundary = f"changeset_{changeset_id}"

        body_parts = [f"--{boundary}", f"Content-Type: multipart/mixed;boundary={changeset_boundary}", ""]

        for i, rec in enumerate(records):
            match_val = rec.get(match_field, "")
            # Escape OData syntax before encoding for the inner request URI.
            match_literal = quote(_odata_string_literal(match_val), safe="")
            uri = (
                f"{self._environment_url}/api/data/v9.2/{entity_set}"
                f"({match_field}={match_literal})"
            )
            import json as _json
            rec_body = _json.dumps(rec, allow_nan=False)

            body_parts.extend([
                f"--{changeset_boundary}",
                "Content-Type: application/http",
                "Content-Transfer-Encoding: binary",
                f"Content-ID: {i + 1}",
                "",
                f"PATCH {uri} HTTP/1.1",
                "Content-Type: application/json",
                f"Content-Length: {len(rec_body)}",
                "Prefer: return=representation",
                "",
                rec_body,
            ])

        body_parts.extend([f"--{changeset_boundary}--", f"--{boundary}--"])
        batch_body = "\r\n".join(body_parts)

        def send():
            return self._session.post(
                f"{self._environment_url}/api/data/v9.2/$batch",
                data=batch_body,
                headers={
                    "Content-Type": f"multipart/mixed;boundary={boundary}",
                    "Authorization": f"Bearer {self._access_token}",
                    "OData-MaxVersion": "4.0",
                    "OData-Version": "4.0",
                },
                timeout=self._timeout * 4,
            )

        can_refresh = getattr(self, "_client_secret", None) or (
            getattr(self, "_username", None) and getattr(self, "_password", None)
        )

        def unauthorized(response):
            # A 401 part rolls back this atomic changeset. It permits the same
            # single auth replay as a 401 on the outer multipart response.
            return response.status_code == 401 or (
                response.status_code in (200, 202)
                and any(status == 401 for _, status, _, _ in self._parse_batch_response(response))
            )

        resp = request_raw(
            self, "POST", send, self.refresh_access_token if can_refresh else None,
            unauthorized=unauthorized,
        )

        created: list[str] = []
        updated: list[str] = []
        errors: list[UpsertError] = []
        success_count = 0
        failure_count = 0

        self._raise_batch_control_error(resp.status_code, resp.headers, resp.text)
        if resp.status_code not in (200, 202):
            detail = self._safe_upstream_detail(resp.text)
            for i, rec in enumerate(records):
                failure_count += 1
                errors.append(UpsertError(
                    record_index=base_index + i,
                    message=f"Batch failed with status {resp.status_code}"
                            + (f": {detail}" if detail else ""),
                ))
        else:
            parts = self._parse_batch_response(resp)
            by_id = {}
            entity_id_by_index: dict[int, str] = {}
            invalid = False
            for position, (content_id, status, headers, body) in enumerate(parts, 1):
                self._raise_batch_control_error(status, headers, body)
                try:
                    index = int(content_id) if content_id is not None else position
                except ValueError:
                    invalid = True
                    continue
                if index in by_id or not 1 <= index <= len(records):
                    invalid = True
                by_id[index] = (status, body)
                entity_id_by_index[index] = self._entity_id_from_part(headers, body)

            # All submitted operations share one atomic changeset. A failed
            # operation rolls back the other records, even if parts are absent
            # or a response includes earlier successful operation statuses.
            failed = next(((status, body) for _, status, _, body in parts
                           if not 200 <= status < 300), None)
            for i, rec in enumerate(records):
                result = by_id.get(i + 1)
                if failed is not None:
                    status, body = result if result and not 200 <= result[0] < 300 else failed
                    message, code = self._batch_error_detail(status, body)
                    errors.append(UpsertError(
                        record_index=base_index + i,
                        message=f"Changeset failed or rolled back: {message}",
                        code=code,
                    ))
                elif invalid or result is None:
                    errors.append(UpsertError(
                        record_index=base_index + i,
                        message="Missing or invalid Dynamics batch response part",
                    ))
                else:
                    success_count += 1
                    target = created if result[0] == 201 else updated
                    # Return the Dynamics record GUID (UpsertResult contract),
                    # not the match-field VALUE; fall back to the match value
                    # only if no id is parseable from the response part (#2408).
                    rid = entity_id_by_index.get(i + 1) or rec.get(
                        match_field, f"record-{base_index + i}"
                    )
                    target.append(rid)
            failure_count = len(errors)

        return UpsertResult(
            success_count=success_count,
            failure_count=failure_count,
            created_ids=created,
            updated_ids=updated,
            errors=errors,
            redact=self._redact_field,
        )

    def _raise_batch_control_error(self, status: int, headers: Mapping[str, str], body: str) -> None:
        if status in (401, 403):
            detail = self._safe_upstream_detail(body)
            raise ConnectorAuthError(
                f"Dynamics {status}" + (f": {detail}" if detail else "")
            )
        if status == 429:
            raise rate_limit_error(
                headers, "Dynamics rate limit hit on POST $batch.", self._retry_backoff,
                max_retry_wait=getattr(self, "_max_retry_wait", 900.0),
            )

    @staticmethod
    def _parse_batch_response(resp: requests.Response) -> list[tuple[str | None, int, Any, str]]:
        """Read nested MIME changesets and the embedded HTTP responses."""
        from email.parser import Parser

        content_type = resp.headers.get("Content-Type", "")
        message = Parser().parsestr(f"Content-Type: {content_type}\n\n{resp.text}")
        parts = []
        for part in message.walk():
            if part.get_content_type() != "application/http":
                continue
            payload = part.get_payload()
            if not isinstance(payload, str):
                continue
            status_line, _, rest = payload.lstrip().partition("\n")
            tokens = status_line.split()
            if len(tokens) < 2 or not tokens[0].startswith("HTTP/") or not tokens[1].isdigit():
                continue
            http = Parser().parsestr(rest)
            parts.append((
                part.get("Content-ID", http.get("Content-ID")),
                int(tokens[1]), http, http.get_payload(),
            ))
        return parts

    @staticmethod
    def _entity_id_from_part(headers: Any, body: str) -> str:
        """Best-effort record GUID for one $batch upsert response part.

        Prefers the ``OData-EntityId`` / ``Location`` header, then an
        ``@odata.editLink`` / ``@odata.id`` in the ``return=representation``
        body. Returns ``""`` when nothing parseable is present.
        """
        import json as _json

        def _guid(ref: str) -> str:
            _, sep, key = (ref or "").rpartition("(")
            return key[:-1] if sep and key.endswith(")") else ""

        for hdr in ("OData-EntityId", "Location"):
            ref = headers.get(hdr) if headers is not None else None
            rid = _guid(ref)
            if rid:
                return rid
        try:
            obj = _json.loads(body) if isinstance(body, str) and body.strip() else {}
        except ValueError:
            obj = {}
        if isinstance(obj, dict):
            for key in ("@odata.editLink", "@odata.id"):
                rid = _guid(obj.get(key, ""))
                if rid:
                    return rid
        return ""

    def _batch_error_detail(self, status: int, body: str) -> tuple[str, str | None]:
        import json

        try:
            payload = json.loads(body)
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            if isinstance(error, dict) and error.get("message"):
                code = error.get("code")
                return (
                    self._redact_field(str(error["message"])),
                    self._redact_field(code) if code is not None else None,
                )
        except json.JSONDecodeError:
            pass
        detail = self._safe_upstream_detail(body)
        return f"HTTP {status}" + (f": {detail}" if detail else ""), str(status)

    # ------------------------------------------------------------------
    # OData query helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_odata_filter(filters: dict[str, Any]) -> str:
        """Translate Python dict to OData $filter expression."""
        parts: list[str] = []
        for key, value in filters.items():
            _validate_identifier(key)
            if value is None:
                parts.append(f"{key} eq null")
            elif isinstance(value, bool):
                parts.append(f"{key} eq {'true' if value else 'false'}")
            elif isinstance(value, (int, float)):
                parts.append(f"{key} eq {value}")
            elif isinstance(value, list):
                or_parts = [f"{key} eq {_odata_string_literal(v)}" for v in value]
                parts.append(f"({' or '.join(or_parts)})")
            else:
                parts.append(f"{key} eq {_odata_string_literal(value)}")
        return " and ".join(parts)

    def _query_all_odata(
        self,
        entity_set: str,
        params: dict[str, Any],
        columns: list[str],
    ) -> pd.DataFrame:
        """Execute an OData query and follow @odata.nextLink pagination."""
        all_records: list[dict[str, Any]] = []
        path = f"/api/data/v9.2/{entity_set}"
        data = self.request("GET", path, params=params)
        records = data.get("value", [])
        all_records.extend(records)
        self._log.info("OData query %s: %d records", entity_set, len(records))

        while data.get("@odata.nextLink"):
            next_url = data["@odata.nextLink"]
            rel_path = next_url.replace(self._environment_url, "")
            data = self.request("GET", rel_path)
            page_records = data.get("value", [])
            all_records.extend(page_records)
            self._log.info("OData page: %d records (total: %d)", len(page_records), len(all_records))

        if not all_records:
            self._log.warning("get_objects(%s): 0 records", entity_set)
            return pd.DataFrame(columns=columns or [])

        return pd.DataFrame(all_records)

    # ------------------------------------------------------------------
    # MSAL auth
    # ------------------------------------------------------------------

    def _auth_client_credentials(self) -> None:
        """App-only auth via client credentials."""
        try:
            result = self._msal_app.acquire_token_for_client(scopes=self._scope)
        except requests.exceptions.RequestException as exc:
            failure = type(exc).__name__
        else:
            failure = None
        if failure is not None:
            raise ConnectorAuthError(f"Dynamics token request failed: {failure}")
        if "access_token" not in result:
            raw = result.get("error_description", result.get("error", "Unknown error"))
            detail = self._safe_upstream_detail(raw)
            raise ConnectorAuthError(
                "Dynamics 365 client credentials auth failed"
                + (f": {detail}" if detail else "")
            )
        self._set_token(result)
        self._log.info("Authenticated via client credentials (env: %s)", self._environment_url)

    def _auth_username_password(self) -> None:
        """Delegated auth via username/password (ROPC)."""
        try:
            result = self._msal_app.acquire_token_by_username_password(
                username=self._username,
                password=self._password,
                scopes=self._scope,
            )
        except requests.exceptions.RequestException as exc:
            failure = type(exc).__name__
        else:
            failure = None
        if failure is not None:
            raise ConnectorAuthError(f"Dynamics token request failed: {failure}")
        if "access_token" not in result:
            raw = result.get("error_description", result.get("error", "Unknown error"))
            detail = self._safe_upstream_detail(raw)
            raise ConnectorAuthError(
                "Dynamics 365 user auth failed" + (f": {detail}" if detail else "")
            )
        self._set_token(result)
        self._log.info("Authenticated via username/password (env: %s)", self._environment_url)

    def _set_token(self, result: dict[str, Any]) -> None:
        self._access_token = result["access_token"]
        self._session.headers["Authorization"] = f"Bearer {self._access_token}"
        self._authenticated = True
        expires_in = result.get("expires_in", 3600)
        self._token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))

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
            self._log.info("Token expires soon or has expired, re-authenticating...")
            self.refresh_access_token()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request to the Dataverse Web API.

        Credential values in *headers* (for example a per-call
        ``Authorization``) are redacted from this call's diagnostics, including
        a nested token refresh. *headers* is read once per call and that copy is
        sent on every attempt, so the values sent are the values registered.

        Returns the decoded JSON body. A 204 response has no body: the result
        is ``{"OData-EntityId": <url>}`` when Dynamics sends that header (for
        example after a create or update), otherwise ``{}``.
        """
        # Guard at the call site, not only in __init__: an instance built
        # without running __init__ (a subclass that skips super().__init__, or
        # DynamicsConnector.__new__) would otherwise hit a bare `requests.`
        # reference below and raise NameError instead of the documented
        # ImportError (#1886).
        if not REQUESTS_AVAILABLE:
            raise ImportError(
                "DynamicsConnector requires `requests`. "
                "Install via `pip install 'siege-utilities[crm]'`."
            )
        snapshot = self._register_request_headers(headers)
        if snapshot is not None:
            headers = snapshot
        self._ensure_connected()
        url = f"{self._environment_url}{path}" if not path.startswith("http") else path
        last_failure = "HTTP error"

        can_refresh = getattr(self, "_client_secret", None) or (
            getattr(self, "_username", None) and getattr(self, "_password", None)
        )
        auth = RefreshOn401(self.refresh_access_token if can_refresh else None)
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
                        **({"headers": dict(headers)} if headers is not None else {}),
                    )
                    if not auth.retry(resp):
                        break
            except requests.exceptions.InvalidJSONError as exc:
                encoding_failure = type(exc).__name__
            except requests.exceptions.RequestException as exc:
                last_failure = type(exc).__name__
                self._log.warning(
                    "Dynamics request attempt %d/%d failed: %s",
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
                    f"Dynamics JSON encoding failed: {encoding_failure}"
                ) from requests.exceptions.InvalidJSONError(encoding_failure)

            if resp.status_code in (401, 403):
                detail = self._extract_error(resp)
                raise ConnectorAuthError(
                    f"Dynamics {resp.status_code}" + (f": {detail}" if detail else "")
                )

            if resp.status_code == 429:
                error = rate_limit_error(
                    resp.headers,
                    f"Dynamics rate limit hit on {method} {self._redact_field(path)}.",
                    backoff_wait(self._retry_backoff, attempt, max_retry_wait),
                    max_retry_wait=max_retry_wait,
                )
                if attempt < attempts:
                    continue
                raise error

            if resp.status_code == 404:
                raise ConnectorNotFoundError(
                    f"Dynamics resource not found: {self._redact_field(path)}"
                )

            if 500 <= resp.status_code < 600:
                last_failure = f"HTTP {resp.status_code}"
                self._log.warning(
                    "Dynamics %s %s 5xx %d attempt %d/%d",
                    method, self._redact_field(path), resp.status_code, attempt, attempts,
                )
                if attempt < attempts:
                    time.sleep(backoff_wait(self._retry_backoff, attempt, max_retry_wait))
                continue

            if resp.status_code == 204:
                entity_id = resp.headers.get("OData-EntityId")
                if entity_id is not None:
                    return {"OData-EntityId": entity_id}
                return {}

            if not (200 <= resp.status_code < 300):
                detail = self._extract_error(resp)
                error = ConnectorError(
                    f"Dynamics {resp.status_code}" + (f": {detail}" if detail else "")
                )
                # Validated numeric status so the redaction boundary's trusted
                # constant keeps it under a short credential (#1846 R-1846-6).
                error.status_code = resp.status_code
                raise error

            try:
                return resp.json()
            except ValueError as exc:
                decoding_failure = type(exc).__name__
            raise ConnectorError(f"Dynamics returned non-JSON: {decoding_failure}")

        raise ConnectorError(
            f"Dynamics request failed after {attempts} "
            f"attempts: {last_failure}"
        )

    def _raw_error_detail(self, body: object, resp: requests.Response) -> object:
        """Dynamics 365 nests the message under ``error.message``.

        Overrides only the body→text navigation; the shared
        _SecretRedactionMixin._extract_error funnels the result through
        _safe_upstream_detail, so value redaction and D3/D4 fail-closed
        behaviour are identical to the other connectors (#1846, #2267).
        """
        if isinstance(body, dict):
            error = body.get("error", {})
            if isinstance(error, dict):
                return error.get("message", resp.text)
            return str(error) or resp.text
        return resp.text
