"""
Connector protocol and shared types for CRM integrations.

Defines the contract that all CRM connectors satisfy, plus supporting
types for bulk operations and error handling. Follows the Gazetteer
Protocol pattern (``geo.gazetteers.base``): narrow, runtime-checkable,
intentionally minimal.

Connectors are primitives — pull/push records. Transformation lives
in ``identifiers/``, ``geo/``, ``reporting/``. No sync scheduling,
no CDC, no conflict resolution beyond dedup.
"""

from __future__ import annotations

import copy
import json
from dataclasses import InitVar, dataclass, field
from dataclasses import fields as _dataclass_fields
from datetime import date, datetime
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import numpy as np
import pandas as pd

from siege_utilities.core._http import redact_secrets

# The secret-redaction funnel, the public-edge boundary mixin, and the typed
# connector error hierarchy now live in the connector-neutral leaf
# ``core._redaction`` (#2296) so the data-side connectors can adopt the same
# funnel. They are re-exported here unchanged so this module's and the
# ``connectors`` package's public surface is byte-identical: CRM connectors keep
# inheriting ``_SecretRedactionMixin`` and callers keep importing the error
# classes from here.
from siege_utilities.core._redaction import (  # noqa: F401  (re-export)
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorRateLimitError,
    _LOG_SUPPRESSED,
    _REDACTION_UNAVAILABLE,
    _SECRET_COLLECTION_FAILED,
    _RedactionFunnel,
    _SecretRedactionMixin,
)


__all__ = [
    "ConnectorProtocol",
    "UpsertResult",
    "UpsertError",
    "ConnectorError",
    "ConnectorAuthError",
    "ConnectorRateLimitError",
    "ConnectorNotFoundError",
]


def sanitize_record(row: dict[str, Any]) -> dict[str, Any]:
    """Return JSON-safe upsert fields without mutating the input row.

    Omit top-level missing fields (None, NaN, NaT, pd.NA). Recurse through
    dicts and lists, keeping explicit nested None as JSON null. Missing
    pandas/numpy sentinels in nested dict values raise ConnectorError with
    the key path. Missing list items become null, preserving their positions.
    Tuples become JSON lists.
    Dates use ISO 8601 and numpy scalars become native Python scalars.
    Scalar leaves that strict JSON cannot encode (such as Decimal or infinity)
    keep their string representation; containers are never stringified.

    Raises:
        ConnectorError: a nested dict contains a missing pandas/numpy sentinel,
            or an unsupported container, invalid JSON object key, circular
            reference, or excessive nesting cannot be represented as JSON.
    """
    try:
        return _sanitize_value(row, path="$", ancestors=set(), top_level=True)
    except RecursionError as exc:
        raise ConnectorError("Record nesting exceeds the JSON recursion limit") from exc


def _sanitize_value(value: Any, *, path: str, ancestors: set[int], top_level: bool) -> Any:
    if isinstance(value, (dict, list, tuple)):
        container_id = id(value)
        if container_id in ancestors:
            raise ConnectorError(f"Circular container reference at {path}")
        ancestors.add(container_id)
        try:
            if isinstance(value, dict):
                sanitized = {}
                for key, child in value.items():
                    try:
                        json.dumps({key: None}, allow_nan=False)
                    except (TypeError, ValueError) as exc:
                        raise ConnectorError(
                            f"Invalid JSON object key at {path}: {key!r}"
                        ) from exc
                    child_path = f"{path}[{key!r}]"
                    # pd.isna on containers returns arrays, not a scalar flag.
                    if pd.api.types.is_scalar(child) and pd.isna(child):
                        if top_level:
                            continue
                        if child is not None:
                            raise ConnectorError(
                                f"Missing pandas/numpy sentinel at {child_path}"
                            )
                    sanitized[key] = _sanitize_value(
                        child, path=child_path, ancestors=ancestors, top_level=False,
                    )
                return sanitized
            return [
                _sanitize_value(
                    child, path=f"{path}[{index}]", ancestors=ancestors, top_level=False,
                )
                for index, child in enumerate(value)
            ]
        finally:
            ancestors.remove(container_id)

    if not pd.api.types.is_scalar(value):
        raise ConnectorError(
            f"Unsupported value or container type {type(value).__name__} at {path}"
        )
    if pd.isna(value):
        return None
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    elif isinstance(value, np.bool_):
        value = bool(value)
    elif isinstance(value, np.integer):
        value = int(value)
    elif isinstance(value, np.floating):
        value = float(value)
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        value = str(value)
    return value


# ---------------------------------------------------------------------------
# Bulk operation result types
# ---------------------------------------------------------------------------


@dataclass(repr=False)
class UpsertError:
    """One failed record in a bulk upsert."""

    record_index: int
    message: str
    field: str | None = None
    code: str | None = None

    def __post_init__(self) -> None:
        for name in ("message", "field", "code"):
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, redact_secrets(str(value)))

    def __repr__(self) -> str:
        values = ", ".join(
            f"{name}={redact_secrets(str(value))!r}" if value is not None else f"{name}=None"
            for name, value in (("message", self.message), ("field", self.field), ("code", self.code))
        )
        return f"UpsertError(record_index={self.record_index}, {values})"


@dataclass(repr=False)
class UpsertResult:
    """Outcome of a bulk upsert operation.

    Never silent — ``failure_count == 0`` is the only success signal.
    Callers must check ``errors`` when ``failure_count > 0`` (SU-1).

    ``copy.copy`` and ``copy.deepcopy`` keep the connector's value-aware
    redactor. ``dataclasses.replace`` cannot: it passes the ``redact`` default
    (``None``), so the copy's repr falls back to key-based redaction, which
    does not mask a configured credential value that appears in an id. To change
    a field and keep the redactor, copy with ``copy.copy`` and assign the
    field, or pass the redactor again with ``redact=`` (#1920).
    """

    success_count: int
    failure_count: int
    created_ids: list[str] = field(default_factory=list)
    updated_ids: list[str] = field(default_factory=list)
    errors: list[UpsertError] = field(default_factory=list)
    # Connector-supplied value-aware redactor (#1846 D1 render-only). Applied
    # ONLY inside __repr__ over a copy; the stored id lists stay byte-identical.
    # An init-only argument kept as a private attribute, not a field, so
    # equality, asdict and deepcopy never copy the bound connector it carries.
    redact: InitVar["Callable[[object], object] | None"] = None

    def __post_init__(self, redact: "Callable[[object], object] | None") -> None:
        self._redact = redact

    def __getstate__(self) -> dict:
        """Pickle the result data only, never the connector's redactor.

        The redactor is a bound connector method: pickling it would either fail
        (the connector's logger adapter holds a local function) or, with
        cloudpickle/dill, carry the whole connector and its credentials into
        the pickled result. An unpickled result renders its repr with the
        key-based fallback redactor.
        """
        state = self.__dict__.copy()
        state["_redact"] = None
        return state

    def __copy__(self) -> "UpsertResult":
        """Shallow copy that keeps the redactor (unlike pickling)."""
        clone = self.__class__.__new__(self.__class__)
        clone.__dict__.update(self.__dict__)
        return clone

    def __deepcopy__(self, memo: dict) -> "UpsertResult":
        """Copy the result data deeply but share the redactor callable."""
        clone = copy.copy(self)
        memo[id(self)] = clone
        for data_field in _dataclass_fields(self):
            setattr(clone, data_field.name, copy.deepcopy(getattr(self, data_field.name), memo))
        return clone

    def __repr__(self) -> str:
        render = self._redact if self._redact is not None else (lambda value: redact_secrets(str(value)))
        created = [render(value) for value in self.created_ids]
        updated = [render(value) for value in self.updated_ids]
        return (
            f"UpsertResult(success_count={self.success_count}, failure_count={self.failure_count}, "
            f"created_ids={created!r}, updated_ids={updated!r}, errors={self.errors!r})"
        )

    @property
    def total(self) -> int:
        return self.success_count + self.failure_count

    @property
    def ok(self) -> bool:
        return self.failure_count == 0


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class ConnectorProtocol(Protocol):
    """CRM connector contract.

    The protocol is intentionally narrow — eight methods. Backends layer
    OAuth token refresh, rate-limit backoff, pagination, and other plumbing
    internally; callers just see this surface.

    Each connector may expose vendor-specific methods beyond the protocol
    (e.g., ``SalesforceConnector.soql()``). The protocol captures the
    shared shape that reporting, dedup, and enrichment pipelines depend on.
    """

    @property
    def provider_name(self) -> str:
        """Human-readable backend identifier (``"salesforce"``, etc.)."""
        ...

    def authenticate(self) -> None:
        """Establish an authenticated session.

        Raises:
            ConnectorAuthError: credentials invalid or auth flow failed.
        """
        ...

    def is_connected(self) -> bool:
        """Whether the connector has an active, authenticated session."""
        ...

    def list_object_types(self) -> list[str]:
        """Available object types (``["Contact", "Account", ...]``)."""
        ...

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
            object_type: CRM object name (``"Contact"``, ``"Opportunity"``).
            fields: Columns to return. ``None`` for a sensible default set.
            filters: Key-value filter criteria (interpretation is
                connector-specific).
            limit: Maximum records to return. ``None`` for all.

        Raises:
            ConnectorNotFoundError: *object_type* does not exist.
            ConnectorAuthError: session expired or insufficient permissions.
            ConnectorRateLimitError: API rate limit hit.
        """
        ...

    def create_record(
        self, object_type: str, data: dict[str, Any]
    ) -> str:
        """Create a single record; return its ID.

        Raises:
            ConnectorError: validation or API failure (never silent).
        """
        ...

    def update_record(
        self, object_type: str, record_id: str, data: dict[str, Any]
    ) -> bool:
        """Update a single record; return ``True`` on success.

        Raises on failure — never returns ``False`` silently (SU-1).
        """
        ...

    def upsert_records(
        self,
        object_type: str,
        records: pd.DataFrame,
        match_field: str,
    ) -> UpsertResult:
        """Bulk create-or-update from a DataFrame.

        Missing values: every connector sanitizes each row before sending it
        (see :func:`sanitize_record`). A top-level ``None``, NaN, NaT or
        ``pd.NA`` is omitted from that record, so the upsert does not send the
        field and does not clear it. To send a top-level null, use
        ``update_record(object_type, record_id, {"Field": None})``; whether
        that clears the field depends on the provider and field. Pandas dtype
        coercion can turn a ``None`` into NaN before sanitizing. Inside a
        nested dict, an explicit ``None`` is sent as JSON null, and a NaN, NaT
        or ``pd.NA`` raises :class:`ConnectorError` before any upsert request.
        Missing list items are sent as null in place. Dates and timestamps are
        sent as ISO 8601 strings and numpy scalars as native Python values. A
        scalar that strict JSON cannot encode, such as infinity or a
        ``Decimal``, is sent as its string form (``"inf"``, ``"1.50"``) rather
        than raising.

        Args:
            object_type: Target CRM object.
            records: DataFrame whose columns map to CRM fields.
            match_field: Column used to match existing records
                (e.g., ``"email"`` for contacts).

        Returns:
            :class:`UpsertResult` with per-record outcome.

        Raises:
            ConnectorAuthError: session expired; raised for the whole call.
            ConnectorRateLimitError: API rate limit hit; raised for the whole
                call.
            ConnectorError: before any upsert request, a nested dict value is
                a missing pandas/numpy value, or a record holds an unsupported
                container, an invalid JSON key, a circular reference or
                nesting too deep to encode. Whether any other failed request
                raises or is reported per record in the returned
                :class:`UpsertResult` depends on the connector.
        """
        ...
