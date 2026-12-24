"""Map Parsons-raised exceptions onto the siege ``ConnectorError`` hierarchy.

Every siege wrapper of a Parsons connector routes its API calls through
:func:`map_parsons_exception` (or the :func:`translate_errors` decorator) so
callers see a single error contract regardless of which Parsons connector
raised. This satisfies ``SU-1`` (errors are not data) and ``SU-2`` (does it
do what it says): the wrapper class advertises ``ConnectorError``, and every
raised exception belongs to that hierarchy or its subclasses.

Design (from P0-4, docs/PARSONS_AUTH_MATRIX.md, and P0-3 spike ANALYSIS.md):

- ``ImportError`` from a Parsons module → :class:`ConnectorError` naming the
  missing extra so the caller knows which ``siege_utilities[parsons-*]``
  extra to install.
- ``requests.exceptions.HTTPError`` (or a subclass) with 401/403 status →
  :class:`ConnectorAuthError`.
- ``requests.exceptions.HTTPError`` with 404 status → :class:`ConnectorNotFoundError`.
- ``requests.exceptions.HTTPError`` with 429 status → :class:`ConnectorRateLimitError`
  (with ``retry_after`` from the ``Retry-After`` header when present).
- Any other Parsons or transport exception → :class:`ConnectorError` with
  ``raise ... from`` chaining so ``exc.__cause__`` preserves the original.
"""

from __future__ import annotations

import functools
from typing import Any, Callable, TypeVar

from ...connectors._protocol import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorRateLimitError,
)

__all__ = [
    "map_parsons_exception",
    "translate_errors",
]


F = TypeVar("F", bound=Callable[..., Any])


def _status_code(exc: BaseException) -> int | None:
    """Best-effort extraction of an HTTP status code from any exception shape.

    Parsons raises ``requests.exceptions.HTTPError`` through most connectors,
    which carries a ``.response`` with ``.status_code``. Some connectors wrap
    the requests exception in their own subclass; the attribute chain is the
    same. Return None if no status is available.
    """
    response = getattr(exc, "response", None)
    if response is None:
        return None
    return getattr(response, "status_code", None)


def _retry_after(exc: BaseException) -> float | None:
    """Extract Retry-After header seconds if present.

    RFC 7231 allows either an integer seconds value OR an HTTP-date. Both
    forms are parsed here — silently returning None on an HTTP-date would
    under-throttle callers who rely on ``exc.retry_after`` to choose sleep
    duration, converting a present-but-unparsed value into a "no signal"
    (per hostile-review 2026-08-24 finding #1).
    """
    response = getattr(exc, "response", None)
    if response is None:
        return None
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    # Integer-seconds form.
    try:
        return float(raw)
    except (TypeError, ValueError):
        pass
    # HTTP-date form. Delegate parsing to stdlib; if that also fails,
    # log a diagnostic (the header was present but unparseable) so the
    # missing signal is observable, then return None.
    try:
        from email.utils import parsedate_to_datetime
        from datetime import datetime, timezone
        parsed = parsedate_to_datetime(raw)
        if parsed is None:
            raise ValueError("parsedate_to_datetime returned None")
        # Normalise to aware UTC (RFC 7231 permits naive local, per RFC
        # 5322; treat as UTC in that case for a conservative estimate).
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        now = datetime.now(tz=timezone.utc)
        delta = (parsed - now).total_seconds()
        return max(delta, 0.0)
    except Exception:  # noqa: BLE001 — return None on any parse failure
        import logging as _lg
        _lg.getLogger(__name__).warning(
            "Retry-After header present but unparseable (%r); "
            "returning None — caller will not throttle correctly.",
            raw,
        )
        return None


def map_parsons_exception(exc: BaseException, *, connector: str | None = None) -> ConnectorError:
    """Translate a Parsons or transport exception to a ``ConnectorError``.

    Never returns ``None``. Never swallows the original. The returned
    exception is meant for ``raise ... from exc`` — the caller is expected
    to preserve chaining.

    Message shape: names only the connector name, HTTP status (if any),
    and the underlying exception's CLASS NAME — never the exception's
    string form. Transport and credential backends may include secrets,
    resolved values, URLs, or connection strings in their message text;
    interpolating that into our public error would leak them into logs,
    PR bodies, and reraise chains. Callers who need the original text
    can inspect ``exc.__cause__`` (which we preserve).

    Args:
        exc: The exception raised by Parsons or its underlying transport.
        connector: Optional connector name for message context
            (e.g., ``"van"``, ``"action_kit"``).

    Returns:
        A ``ConnectorError`` (or subclass) with a sanitized message and
        the original preserved via chaining at the raise site.
    """
    prefix = f"[{connector}] " if connector else ""
    cls = type(exc).__name__

    if isinstance(exc, ImportError):
        # ImportError message is safe to include (module name only, no
        # credentials); it's actionable for the "which extra to install"
        # signal.
        return ConnectorError(
            f"{prefix}Parsons module import failed ({cls}). "
            f"Install the correct siege_utilities[parsons-*] extra "
            f"(see docs/PARSONS_DEP_MATRIX.md)."
        )

    status = _status_code(exc)
    if status in (401, 403):
        return ConnectorAuthError(
            f"{prefix}Authentication failed (HTTP {status}; cause: {cls})"
        )
    if status == 404:
        return ConnectorNotFoundError(
            f"{prefix}Resource not found (HTTP 404; cause: {cls})"
        )
    if status == 429:
        return ConnectorRateLimitError(
            f"{prefix}Rate limit exceeded (HTTP 429; cause: {cls})",
            retry_after=_retry_after(exc),
        )

    return ConnectorError(f"{prefix}{cls}")


def translate_errors(connector: str) -> Callable[[F], F]:
    """Decorator wrapping a wrapper-method body so raises → ``ConnectorError``.

    Preserves ``ConnectorError`` subclasses if raised directly by the wrapper
    (e.g., the wrapper raises ``ConnectorAuthError`` after inspecting a
    credential dict) so we don't double-wrap.

    Synchronous-only. Applying this decorator to a coroutine function is
    rejected at decoration time with :class:`TypeError` — the synchronous
    wrapper cannot observe or translate exceptions raised inside an
    ``await``. Native ``async`` support can be added later without
    breaking sync callers.
    """
    import inspect

    def decorator(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):
            raise TypeError(
                f"translate_errors({connector!r}) does not support coroutine "
                f"functions; wrap the sync body only, or add native async "
                f"translation before decorating {fn.__qualname__!r}."
            )

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                result = fn(*args, **kwargs)
            except ConnectorError:
                # already in our hierarchy — don't double-wrap
                raise
            except Exception as exc:  # noqa: BLE001
                raise map_parsons_exception(exc, connector=connector) from exc

            # Defense-in-depth beyond the decoration-time
            # iscoroutinefunction() guard: a *plain* function (not declared
            # ``async def``) can still RETURN a coroutine — e.g.
            # ``def f(): return some_async()`` — which slips past the
            # decoration-time check. The sync wrapper cannot await it, so
            # any exception raised inside that coroutine would never reach
            # this try/except and would escape untranslated (surfacing
            # instead as a "coroutine was never awaited" RuntimeWarning).
            # Fail loud, and close the orphan coroutine so the warning does
            # not fire. (#1168 item E.)
            if inspect.iscoroutine(result):
                result.close()
                raise TypeError(
                    f"translate_errors({connector!r}) wrapped a function that "
                    f"returned a coroutine ({fn.__qualname__!r}); the sync "
                    f"wrapper cannot await it, so exceptions inside it would "
                    f"escape untranslated. Make the wrapped body synchronous, "
                    f"or add native async translation before decorating."
                )
            return result

        return wrapper  # type: ignore[return-value]

    return decorator
