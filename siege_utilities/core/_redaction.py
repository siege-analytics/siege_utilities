"""Connector-neutral secret-redaction funnel and typed error hierarchy.

Extracted from ``connectors/_protocol.py`` (#2296) so the redaction funnel
(``_redact``/``_redact_field``/``_safe_upstream_detail``) and the typed error
hierarchy are a shared leaf that BOTH the CRM connectors (via the full
``_SecretRedactionMixin`` public-edge boundary) and the data-side connectors
(Snowflake, PostGIS, DuckDB areal, Spark) can adopt.

Two layers, so a connector picks only what it needs:

* :class:`_RedactionFunnel` -- secret collection plus the three value-aware
  redaction methods. NO ``__init_subclass__`` boundary: adopting it does not
  rewrap public methods and does not rebuild exceptions, so a data connector
  keeps its own exception types and ``raise ... from e`` cause chaining and
  simply routes the credential-bearing ``{e}`` detail through ``self._redact``.
* :class:`_SecretRedactionMixin` -- the full CRM public-edge boundary
  (``__init_subclass__`` wrapping, ``_extract_error``, the invocation-secret
  scope, logger adapter). Behaviour is unchanged from when it lived in
  ``_protocol.py``; CRM connectors keep inheriting it.

Import-light on purpose (no numpy/pandas/requests at module top) so the leaf
stays a dependency-free sibling of ``core._http``.
"""

from __future__ import annotations

import contextvars
import math
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # annotation-only; avoids a runtime import of requests here
    import requests

from siege_utilities.core._http import _MIN_SECRET_VALUE_LEN, _SECRET_HEADERS, redact_secrets

# Distinct fail-closed signal: secret collection could not be trusted, so the
# caller must not emit any upstream text it cannot prove secret-free.
_SECRET_COLLECTION_FAILED = object()
# Constant substituted when redaction is unavailable. Carries no upstream detail.
_REDACTION_UNAVAILABLE = "[secret-redaction unavailable]"
# Fixed log message when a record cannot be safely rendered (short credential or
# failed collection with a non-literal template).
_LOG_SUPPRESSED = "[log message suppressed]"
# Per-thread re-entrancy guard: while the boundary is sanitizing one exception,
# a nested failure in a wrapped public callable (e.g. a hostile secret getter)
# re-raises raw so fail-closed collection handles it rather than recursing.
_boundary_state = threading.local()


class _InvocationSecrets:
    """Credentials sent by the current public connector call.

    Per-call values (a request's own ``Authorization`` header, an OAuth
    authorization code) are not instance configuration, so ``_secret_values``
    cannot see them on its own. The outermost public call opens one of these;
    nested public calls (token refresh, a ``request`` inside a read method) add
    to the same one; it is dropped when the outermost call ends, after the
    boundary has sanitized any exception. ``failed`` records a collection that
    could not complete, which makes every diagnostic fall back to the trusted
    constant for the rest of the call.
    """

    __slots__ = ("values", "failed")

    def __init__(self) -> None:
        self.values: list[str] = []
        self.failed = False

    def add(self, value: str) -> None:
        if value and value not in self.values:
            self.values.append(value)


# Context-local, so concurrent threads and asyncio tasks never share a call's
# credentials, and nothing outlives the public call that registered it.
_invocation_secrets: contextvars.ContextVar[_InvocationSecrets | None] = contextvars.ContextVar(
    "connector_invocation_secrets", default=None,
)
# Request header names whose values are credentials (the same names the
# key-based redactor recognizes), compared case-insensitively.
_CREDENTIAL_HEADERS = frozenset(_SECRET_HEADERS.split("|"))
# Header values carrying an auth scheme: "<scheme> <credential>".
_SCHEMED_HEADERS = frozenset({"authorization", "proxy-authorization"})


def _enter_invocation() -> contextvars.Token | None:
    """Open the call's credential scope unless an outer public call owns one."""
    if _invocation_secrets.get() is not None:
        return None
    return _invocation_secrets.set(_InvocationSecrets())


def _exit_invocation(token: contextvars.Token | None) -> None:
    if token is not None:
        _invocation_secrets.reset(token)


__all__ = [
    "ConnectorAuthError",
    "ConnectorError",
    "ConnectorNotFoundError",
    "ConnectorRateLimitError",
]


# ---------------------------------------------------------------------------
# Redaction funnel (connector-neutral base; no public-edge boundary)
# ---------------------------------------------------------------------------


class _RedactionFunnel:
    """Value-aware redaction of an instance's own configured secret values.

    The connector-neutral half of the old ``_SecretRedactionMixin``: secret
    collection plus the three diagnostic redaction methods. Adopt this on a
    connector that stores credentials but should KEEP its own exception types
    and ``raise ... from e`` chaining (data-side connectors, #2296). Route the
    credential-bearing upstream detail through :meth:`_redact` /
    :meth:`_safe_upstream_detail` / :meth:`_redact_field` at the raise/log site.

    Diagnostic text only -- exception messages/reprs and log records. NEVER
    applied to outgoing request payloads, URLs, or headers (those must stay
    byte-identical; see #1846 B2 item 4). Override :attr:`_SECRET_ATTRS` to name
    the instance attributes that hold this connector's credentials.
    """

    _SECRET_ATTRS = (
        "_client_secret", "_access_token", "_refresh_token", "_password", "_api_key",
        "_security_token",
    )

    def _secret_values(self) -> "list[str] | object":
        """Configured and per-call secret values to redact, or the fail-closed signal.

        Returns a list of the instance's own secret strings plus the
        credentials registered by the current public call (see
        ``_register_invocation_secret``), or ``_SECRET_COLLECTION_FAILED`` when
        collection could not complete. A caller-supplied header mapping is
        untrusted: its ``.get`` may be a hostile override that raises anything
        (its own exception text can carry a secret). Any such failure, or a
        per-call collection that failed, yields the fail-closed signal rather
        than a partial list, so ``_redact`` cannot emit text it did not fully
        scan. The broad handler is reviewed in
        scripts/exception_contracts_allowlist.json (#1846 B2 D5).
        """
        try:
            invocation = _invocation_secrets.get()
            if invocation is not None and invocation.failed:
                return _SECRET_COLLECTION_FAILED
            values: list[str] = []
            for attr in self._SECRET_ATTRS:
                value = getattr(self, attr, None)
                if isinstance(value, str) and value:
                    values.append(value)
            session = getattr(self, "_session", None)
            headers = getattr(session, "headers", None)
            if headers is not None:
                for header in ("Authorization", "X-Api-Key"):
                    raw = headers.get(header)
                    if isinstance(raw, str) and raw:
                        values.append(raw[7:] if raw[:7].lower() == "bearer " else raw)
            if invocation is not None:
                values.extend(invocation.values)
            return values
        except Exception:
            # Build the signal AFTER the except so no raise chains the caught
            # exception (whose text may hold a secret) into __context__.
            return _SECRET_COLLECTION_FAILED

    def _redact(self, text: object) -> str:
        """Key-based plus configured-value redaction for diagnostic text.

        Fails closed: when secret collection could not be trusted, return a
        constant carrying no upstream detail rather than text scanned only by
        the key-based pass (which cannot remove an un-enumerated secret value).
        """
        values = self._secret_values()
        if values is _SECRET_COLLECTION_FAILED:
            return _REDACTION_UNAVAILABLE
        return redact_secrets(str(text), values=values)

    def _safe_upstream_detail(self, text: object, *, limit: int = 200) -> str | None:
        """Value+syntax-redacted upstream text, or ``None`` when untrustworthy.

        Returns ``None`` (caller must fall back to trusted constants only) when
        secret collection failed, or when any configured secret is shorter than
        the value redactor's minimum length -- such a secret is not removed by
        value replacement (short strings are skipped so common words cannot
        blank diagnostics), so echoing upstream text could expose it. Value
        redaction runs on the full text before truncation, so a long secret is
        removed in full rather than merely having its tail cut (#1846 B2 D3/D4).
        """
        values = self._secret_values()
        if values is _SECRET_COLLECTION_FAILED:
            return None
        if any(len(value) < _MIN_SECRET_VALUE_LEN for value in values):
            return None
        return redact_secrets(str(text), values=values)[:limit]

    def _redact_field(self, value: object) -> object:
        """Value-aware redaction for one diagnostic field (D3 all-paths).

        ``None`` stays ``None``. Otherwise return the configured-value-redacted
        text, or the trusted ``[REDACTED]`` constant when a configured credential
        is too short to remove by value (D3 suppression) or collection failed.
        This is the render-safe transform for UpsertError fields and the
        rendered repr copy of returned ids; it never mutates the stored value.
        """
        if value is None:
            return None
        detail = self._safe_upstream_detail(str(value))
        return "[REDACTED]" if detail is None else detail


# ---------------------------------------------------------------------------
# Error hierarchy
# ---------------------------------------------------------------------------


class ConnectorError(Exception):
    """Base for all connector errors."""

    def __init__(self, message: str) -> None:
        super().__init__(redact_secrets(str(message)))


class ConnectorAuthError(ConnectorError):
    """Authentication or authorization failure."""


class ConnectorRateLimitError(ConnectorError):
    """API rate limit exceeded."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ConnectorNotFoundError(ConnectorError):
    """Requested object type or record not found."""


# ---------------------------------------------------------------------------
# Full CRM public-edge redaction boundary
# ---------------------------------------------------------------------------


class _SecretRedactionMixin(_RedactionFunnel):
    """Connector-boundary redaction of the instance's own configured secret
    values.

    Diagnostic text only -- exception messages/reprs, log records, and
    UpsertResult/UpsertError reprs. NEVER applied to outgoing request payloads,
    URLs, or headers (those must stay byte-identical; see #1846 B2 item 4).

    Inherits the value-aware redaction funnel from :class:`_RedactionFunnel`
    and adds the public-edge runtime boundary: every public connector callable
    is wrapped so any exception leaving it is re-raised as a sanitized same-class
    copy. CRM connectors inherit this class.
    """

    @property
    def _log(self):
        """Instance logger that redacts this connector's configured values.

        Every record emitted through this adapter is redacted against the
        instance's own secret values, so a log site that interpolates a value
        equal to a configured long credential cannot leak it even without an
        explicit ``_redact_field`` call. Short configured values still need
        site-level suppression via ``_redact_field`` (the shared length floor
        keeps the adapter from blanking common short strings). Cached per
        instance; the bound thunk re-reads ``self._secret_values`` at log time
        so both later credential changes and a replaced collection policy are
        observed rather than frozen at cache time.
        """
        adapter = self.__dict__.get("_redacting_log")
        if adapter is None:
            import logging

            from siege_utilities.connectors._http import RedactingLogger

            adapter = RedactingLogger(
                logging.getLogger(type(self).__module__),
                {"secret_values": lambda: self._secret_values()},
            )
            self.__dict__["_redacting_log"] = adapter
        return adapter

    def _register_invocation_secret(self, value: object) -> None:
        """Treat *value* as a secret for the rest of the current public call.

        For credentials a public call sends that are not instance configuration
        (an OAuth authorization code). Read-only: the value sent is unchanged.
        Only an exact ``str`` is collected. Anything else fails closed, so every
        diagnostic for the rest of the call becomes the trusted constant. That
        includes a ``str`` subclass, whose ``encode`` (called when the form is
        encoded) may send text other than what it reads as. Its own methods
        never run here. Must run inside a public connector call, whose
        boundary owns the scope.
        """
        invocation = _invocation_secrets.get()
        if invocation is None:
            raise RuntimeError("per-call credentials must be registered inside a public connector call")
        if type(value) is str:
            invocation.add(value)
        else:
            invocation.failed = True

    def _register_request_headers(self, headers: object) -> "dict | None":
        """Snapshot a caller's per-call headers and register their credentials.

        Returns ``dict(headers)``, the one copy the caller should send, so the
        values registered are exactly the values sent (a mapping that returns
        different values on each read cannot send an unregistered one). Returns
        ``None`` when *headers* is ``None`` or could not be read.

        Recognized credential header names (``Authorization``,
        ``Proxy-Authorization``, ``X-Api-Key`` and the other names the key-based
        redactor knows) are matched case-insensitively and ignoring surrounding
        whitespace. The raw value is registered, plus the credential after an
        auth scheme (``Bearer <token>``, any whitespace); a bytes value is
        registered in its latin-1 and UTF-8 decodings. Other headers are
        ordinary data and are not registered. A ``None`` value is skipped
        (requests drops it, so nothing is sent).

        Only exact ``str`` and ``bytes`` names and credential values are
        collected, through their builtin methods. A subclass can override
        ``decode``, ``encode`` or other methods the transport calls when it
        sends the value, so what is sent cannot be known from the object. Any
        subclass name, or subclass credential value, therefore fails closed
        for the rest of the call. Its own methods never run here. The mapping
        is caller-supplied and untrusted: if copying it fails, or a name or
        credential value is of any other type, collection also fails closed.
        Read-only: the snapshot is not modified, and every value is still sent
        as supplied. The broad handler is reviewed in
        scripts/exception_contracts_allowlist.json.
        """
        if headers is None:
            return None
        invocation = _invocation_secrets.get()
        if invocation is None:
            raise RuntimeError("per-call credentials must be registered inside a public connector call")
        try:
            snapshot = dict(headers)
            failed = False
            for name, raw in snapshot.items():
                if type(name) is bytes:
                    name = name.decode("latin-1")
                elif type(name) is not str:
                    failed = True
                    continue
                key = name.strip().lower()
                if key not in _CREDENTIAL_HEADERS or raw is None:
                    continue
                if type(raw) is bytes:
                    # Valid UTF-8 adds its exact text; invalid bytes add a
                    # replacement-character string, which only over-redacts.
                    texts = [raw.decode("latin-1"), raw.decode("utf-8", errors="replace")]
                elif type(raw) is str:
                    texts = [raw]
                else:
                    failed = True
                    continue
                for text in texts:
                    invocation.add(text)
                    parts = text.split(None, 1)
                    if key in _SCHEMED_HEADERS and len(parts) == 2 and parts[1].strip():
                        invocation.add(parts[1].strip())
        except Exception:
            invocation.failed = True
            return None
        if failed:
            invocation.failed = True
        return snapshot

    def _extract_error(self, resp: "requests.Response") -> str | None:
        """Value-redacted upstream detail for a failed HTTP response, or None.

        Shared across connectors (#2267) so the redaction step cannot be
        forgotten: the per-API JSON body → raw-text navigation is the only
        variable part (overridable via :meth:`_raw_error_detail`); the result
        is ALWAYS funnelled through :meth:`_safe_upstream_detail`, which value-
        redacts the full text before the length bound and fails closed to
        ``None`` when secret collection is untrustworthy (#1846 B2 D3/D4/D5).
        """
        try:
            body = resp.json()
        except ValueError:
            return self._safe_upstream_detail(resp.text)
        return self._safe_upstream_detail(self._raw_error_detail(body, resp))

    def _raw_error_detail(self, body: object, resp: "requests.Response") -> object:
        """Navigate a parsed JSON error body to the upstream message text.

        Default shape: a dict's ``message`` (then ``error``) field, else the
        raw response text. Connectors whose API nests the message differently
        override this hook only; the redaction funnel in :meth:`_extract_error`
        stays shared. The return value is redacted by the caller and MUST NOT
        be raised or logged directly.
        """
        if isinstance(body, dict):
            return body.get("message", body.get("error", resp.text))
        return resp.text

    # -- Public-edge redaction boundary (#1846 R-1846-5/6) -------------------
    # One runtime boundary enforced here, not site by site: every public
    # connector callable (methods, __init__, coroutines, generators and
    # property/classmethod/staticmethod descriptors) is wrapped so any exception
    # leaving it is re-raised as the same class with a sanitized message, and the
    # RedactingLogger sanitizes the final rendered record. Per-site
    # ``_redact_field`` calls above stay as defense in depth. The transport path
    # (URLs, headers, payloads) is never touched, so request bytes are identical.
    # Out of scope: methods added after class creation, inherited non-mixin
    # methods, and arbitrary in-process side channels (warnings, other loggers).

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name, attr in list(vars(cls).items()):
            wrapped = _SecretRedactionMixin._wrap_attr(name, attr)
            if wrapped is not None:
                setattr(cls, name, wrapped)

    @staticmethod
    def _wants_wrap(name, func):
        import inspect

        if not inspect.isfunction(func):
            return False
        if getattr(func, "_secret_boundary", False):
            return False
        return name == "__init__" or not name.startswith("_")

    @staticmethod
    def _wrap_attr(name, attr):
        """Return a boundary-wrapped replacement for a public attr, or None."""
        import inspect

        if isinstance(attr, (staticmethod, classmethod)):
            inner = attr.__func__
            if not _SecretRedactionMixin._wants_wrap(name, inner):
                return None
            # #1846 R-1846-7 F3: a class/static method has no instance, so the
            # instance-shaped boundary would bind ``cls``/the first arg as
            # ``self`` and raise a secondary TypeError/AttributeError. Wrap with a
            # contextless boundary: classmethod forwards ``cls``, staticmethod
            # takes no receiver, and any failure becomes the trusted constant.
            wrapped = _SecretRedactionMixin._wrap_contextless(
                inner, receiver=isinstance(attr, classmethod)
            )
            return type(attr)(wrapped)
        if isinstance(attr, property):
            parts = (attr.fget, attr.fset, attr.fdel)
            new = tuple(
                _SecretRedactionMixin._wrap_callable(part)
                if (part is not None and not getattr(part, "_secret_boundary", False))
                else part
                for part in parts
            )
            if new == parts:
                return None
            return property(new[0], new[1], new[2], attr.__doc__)
        if inspect.isfunction(attr) and _SecretRedactionMixin._wants_wrap(name, attr):
            return _SecretRedactionMixin._wrap_callable(attr)
        return None

    @staticmethod
    def _wrap_callable(func):
        """Wrap a sync/async/generator callable so exceptions are sanitized."""
        import functools
        import inspect

        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def boundary(self, *args, **kwargs):
                # The per-call credential scope spans the whole call and closes
                # only after sanitization, so the sanitized text sees it.
                scope = _enter_invocation()
                try:
                    return await func(self, *args, **kwargs)
                except Exception as exc:
                    sanitized = _SecretRedactionMixin._sanitize_or_reraise(self, exc, func)
                    raise sanitized from None
                finally:
                    _exit_invocation(scope)
        elif inspect.isasyncgenfunction(func):
            @functools.wraps(func)
            async def boundary(self, *args, **kwargs):
                # #1846 R-1846-7 F4: drive the inner async generator and forward
                # the full protocol -- asend (values), athrow (exceptions) and
                # aclose (GeneratorExit -> inner finally) -- instead of a plain
                # ``async for ... yield`` adapter that drops send/throw/close.
                # Exceptions escaping the inner generator are sanitized.
                agen = func(self, *args, **kwargs)
                try:
                    item = await agen.__anext__()
                except StopAsyncIteration:
                    return
                except Exception as exc:
                    raise _SecretRedactionMixin._sanitize_or_reraise(self, exc, func) from None
                while True:
                    try:
                        sent = yield item
                    except GeneratorExit:
                        await agen.aclose()
                        raise
                    except BaseException as thrown:
                        try:
                            item = await agen.athrow(thrown)
                        except StopAsyncIteration:
                            return
                        except Exception as exc:
                            raise _SecretRedactionMixin._sanitize_or_reraise(self, exc, func) from None
                    else:
                        try:
                            item = await agen.asend(sent)
                        except StopAsyncIteration:
                            return
                        except Exception as exc:
                            raise _SecretRedactionMixin._sanitize_or_reraise(self, exc, func) from None
        elif inspect.isgeneratorfunction(func):
            @functools.wraps(func)
            def boundary(self, *args, **kwargs):
                try:
                    yield from func(self, *args, **kwargs)
                except Exception as exc:
                    sanitized = _SecretRedactionMixin._sanitize_or_reraise(self, exc, func)
                    raise sanitized from None
        else:
            @functools.wraps(func)
            def boundary(self, *args, **kwargs):
                # The per-call credential scope spans the whole call (nested
                # public calls reuse it) and closes only after sanitization.
                scope = _enter_invocation()
                try:
                    try:
                        return func(self, *args, **kwargs)
                    except Exception as exc:
                        sanitized = _SecretRedactionMixin._sanitize_or_reraise(self, exc, func)
                finally:
                    _exit_invocation(scope)
                # Raise OUTSIDE the except block so the sanitized exception
                # carries no implicit __context__ (and ``from None`` clears
                # __cause__). Async/generator variants raise inside the handler;
                # their suppressed outer __context__ is a documented limit.
                raise sanitized from None

        boundary._secret_boundary = True
        return boundary

    @staticmethod
    def _wrap_contextless(func, *, receiver):
        """Wrap a classmethod/staticmethod (#1846 R-1846-7 F3).

        There is no instance, so there is no configured credential to redact
        against: any failure becomes the trusted constant for the SAME class via
        ``_sanitize_contextless``. ``receiver`` is True for classmethods (the
        bound ``cls`` is forwarded) and False for staticmethods (no receiver);
        the enclosing descriptor rebinds the returned plain function.
        """
        import functools

        if receiver:
            @functools.wraps(func)
            def boundary(cls, *args, **kwargs):
                try:
                    return func(cls, *args, **kwargs)
                except Exception as exc:
                    raise _SecretRedactionMixin._sanitize_contextless(exc) from None
        else:
            @functools.wraps(func)
            def boundary(*args, **kwargs):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    raise _SecretRedactionMixin._sanitize_contextless(exc) from None

        boundary._secret_boundary = True
        return boundary

    @staticmethod
    def _sanitize_or_reraise(self, exc, func):
        """Sanitize *exc*, or re-raise raw if already sanitizing on this thread.

        Re-entrancy (a hostile secret getter calling a wrapped public method
        during sanitization) re-raises raw so fail-closed collection handles it
        rather than recursing. ``__init__`` is sanitized like any other boundary
        callable: a post-registration fault redacts the stored credential, and a
        pre-registration validation error ("...are required") carries no stored
        or interpolated secret, so value-redaction leaves its trusted literal
        intact. (Limit: a constructor that inlined a caller-passed secret into a
        pre-registration message could not value-redact it; current connectors
        never do, and the short-credential constant covers any that later did.)
        """
        if getattr(_boundary_state, "active", False):
            raise exc
        return self._sanitize_exception(exc)

    def _sanitize_exception(self, exc):
        """Return a sanitized exception; never raise, never leave raw text.

        Read every exception metadatum ONCE inside a single fail-closed guard
        (#1846 R-1846-7 F2): a faulting getter or ``__str__`` cannot be re-read,
        and any failure goes straight to the ``ConnectorError`` constant fallback
        carrying ``.original_type``. The SAME class is rebuilt from only the
        sanitized message; only the validated numeric scalars captured in that one
        read are set on it -- original attributes are NEVER copied back, so a rich
        exception whose ``__str__`` renders ``status_code``/``retry_after`` cannot
        restore raw text. The raw exception reference is dropped before returning
        so a frame-locals capture cannot retain it.
        """
        original_type = type(exc).__name__
        _boundary_state.active = True
        try:
            status = self._validated_status(exc)
            retry_after = self._validated_retry_after(exc)
            message = self._boundary_message(exc, status)
            read_ok = True
        except Exception:
            read_ok = False
        finally:
            _boundary_state.active = False
        if not read_ok:
            # Fail closed: a metadata getter or __str__ raised. Nothing is
            # re-read; emit the bare class-name constant.
            rebuilt = self._constant_error(original_type)
            del exc
            return rebuilt
        try:
            rebuilt = exc.__class__(message)
            rebuilt.args = (message,)
            self._apply_validated_scalars(rebuilt, status, retry_after)
        except Exception:
            # The class cannot be rebuilt from one message (pydantic
            # ValidationError, json.JSONDecodeError, codec errors) or a scalar
            # set failed: fall back to ConnectorError carrying the SAME
            # sanitized message (never re-read from the original) and
            # ``original_type``, plus the same validated scalars.
            rebuilt = self._constant_error(original_type, message)
            self._apply_validated_scalars(rebuilt, status, retry_after)
        del exc
        return rebuilt

    @staticmethod
    def _sanitize_contextless(exc):
        """Sanitize an exception from a class/static method (no instance creds).

        With no instance there is no configured value to redact against, so the
        message is always the trusted constant (class name plus a validated
        numeric HTTP status). The SAME class is rebuilt so callers still catch
        their own type; a class that cannot be rebuilt from one message falls back
        to ``ConnectorError`` carrying ``.original_type``. Metadata is read once
        under the same fail-closed guard as the instance path.
        """
        original_type = type(exc).__name__
        _boundary_state.active = True
        try:
            status = _SecretRedactionMixin._validated_status(exc)
            retry_after = _SecretRedactionMixin._validated_retry_after(exc)
            label = f"{original_type} (HTTP {status})" if status is not None else original_type
            read_ok = True
        except Exception:
            read_ok = False
        finally:
            _boundary_state.active = False
        if not read_ok:
            return _SecretRedactionMixin._constant_error(original_type)
        try:
            rebuilt = exc.__class__(label)
            rebuilt.args = (label,)
            _SecretRedactionMixin._apply_validated_scalars(rebuilt, status, retry_after)
        except Exception:
            rebuilt = _SecretRedactionMixin._constant_error(original_type, label)
            _SecretRedactionMixin._apply_validated_scalars(rebuilt, status, retry_after)
        return rebuilt

    @staticmethod
    def _constant_error(original_type, detail=None):
        """A ``ConnectorError`` naming *original_type*, with *detail* when given.

        *detail* must already be sanitized (the boundary message or the trusted
        label); it is never read from the original exception here. With no or
        an empty detail, or a detail that already starts with the class name (the
        trusted constant used under short or failed collection), the text is
        that constant; otherwise it is ``"<original_type>: <detail>"``.
        """
        if not detail or detail.startswith(original_type):
            text = detail or original_type
        else:
            text = f"{original_type}: {detail}"
        rebuilt = ConnectorError(text)
        rebuilt.original_type = original_type
        return rebuilt

    @staticmethod
    def _apply_validated_scalars(rebuilt, status, retry_after):
        """Set ONLY the validated numeric scalars captured in the single read.

        Never copies original attributes back: ``status``/``retry_after`` here are
        already proven safe (a plain ``int`` in range / an exact ``int``/``float``
        that is either non-finite or non-negative), so setting them cannot restore
        raw credential text.
        """
        if status is not None:
            rebuilt.status_code = status
            rebuilt.status = status
        if retry_after is not None:
            rebuilt.retry_after = retry_after

    @staticmethod
    def _validated_status(exc):
        """A plausible HTTP status int from *exc*, else None.

        Only a *plain* ``int`` (``type(x) is int``, so ``bool`` and hostile int
        subclasses whose ``__format__``/``__str__`` could render a credential are
        rejected) in the 100-599 range. Never parsed from text.
        """
        for attr in ("status_code", "status"):
            value = getattr(exc, attr, None)
            if type(value) is int and 100 <= value <= 599:
                return value
        return None

    @staticmethod
    def _validated_retry_after(exc):
        """A safe retry-after scalar from *exc*, else None.

        Requires an exact ``int``/``float`` (``type(x) in (int, float)``, so
        ``bool``, int/float subclasses with a hostile ``__str__``/``__format__``,
        strings and arbitrary objects are all dropped). A plain number cannot
        carry credential text; the exact-type check is the leak guard.

        Finiteness is handled asymmetrically: a NON-finite value (``inf``/``nan``)
        passes through because the B1 over-cap contract surfaces it as the "over
        cap, do not sleep" sentinel (test_connector_over_cap_raises_without_sleep).
        A FINITE value must be non-negative; a negative finite ``retry_after`` is
        dropped. ``nan >= 0`` is False, so the non-finite carve-out is checked
        first to preserve the sentinel.
        """
        value = getattr(exc, "retry_after", None)
        if type(value) in (int, float) and (not math.isfinite(value) or value >= 0):
            return value
        return None

    def _boundary_message(self, exc, status):
        """Sanitized message: a trusted constant, or the value-redacted message.

        Strict short policy (#1846 R-1846-6/7): when any configured credential is
        under the length floor or collection failed, emit ONLY a trusted constant
        -- the class name plus the pre-validated numeric HTTP ``status`` captured
        by the single metadata read -- because reversible encodings
        (percent/base64/HTML/hex/newline) make residual scanning unsafe.
        Otherwise value-redact the rendered message against configured values.
        ``status`` is read once by the caller and never re-read here.
        """
        values = self._secret_values()
        failed = values is _SECRET_COLLECTION_FAILED
        short = (not failed) and any(len(value) < _MIN_SECRET_VALUE_LEN for value in values)
        if failed or short:
            label = type(exc).__name__
            return f"{label} (HTTP {status})" if status is not None else label
        return redact_secrets(str(exc), values=values)
