"""Dependency-free connector contract types (#2295).

The CRM connector contract — the :class:`ConnectorProtocol` surface and the
bulk-upsert result/error dataclasses — is pure-Python and must be importable
on a minimal install so a caller can name the protocol it depends on and the
result type it inspects without pulling pandas/numpy. The heavy record
sanitization helpers (``sanitize_record``) and the concrete connectors that
need pandas/numpy stay in ``_protocol`` and the backend modules; those types
are re-exported from ``_protocol`` unchanged so this relocation keeps every
existing import path byte-identical.

See #2074 / #2266 / #2296 (core-vs-extras import hygiene) and the
``geo.crosswalk._exceptions`` / ``core._redaction`` leaf-module precedents.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import InitVar, dataclass, field
from dataclasses import fields as _dataclass_fields
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from siege_utilities.core._http import redact_secrets

if TYPE_CHECKING:  # pragma: no cover - annotations only (PEP 563 strings at runtime)
    import pandas as pd

__all__ = [
    "ConnectorProtocol",
    "UpsertError",
    "UpsertResult",
]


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
    redactor. ``dataclasses.replace`` cannot — and neither can Python 3.13's
    ``copy.replace`` — because both reconstruct through ``__init__``, so the
    ``redact`` init-only argument falls back to its ``None`` default and the
    copy's repr reverts to key-based redaction, which does not mask a configured
    credential value that appears in an id. The redactor has no public attribute
    to re-supply (it is held as the private ``_redact``), so the public recipe
    is ``copy.copy`` then assign the changed field. If you must use
    ``dataclasses.replace``, re-pass the private ``redact=result._redact``
    (#1920, #2003 S3-2/S4-3).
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
