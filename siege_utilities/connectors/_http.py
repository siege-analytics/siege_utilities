"""Shared OAuth replay and diagnostic handling for CRM transports."""

import logging
import time
from collections.abc import Callable, Mapping

from siege_utilities.core._http import _MIN_SECRET_VALUE_LEN, redact_secrets
from siege_utilities.connectors._protocol import (
    _LOG_SUPPRESSED,
    ConnectorAuthError,
    ConnectorError,
)
from siege_utilities.connectors._retry import backoff_wait, rate_limit_error, retry_attempts


class RedactingLogger(logging.LoggerAdapter):
    """Remove secrets before creating a record, including its message args.

    When bound to a connector (``extra={"secret_values": conn._secret_values}``)
    every record is additionally redacted against that connector's configured
    secret values, so a connector's own log line cannot echo a configured
    credential even if a new call site forgets to redact its arguments. The
    module-level logger (``extra={}``) keeps only the key/syntax redaction.
    Value redaction honours the shared length floor, so short configured values
    are still suppressed at the call site via ``_redact_field``.
    """

    def log(self, level, msg, *args, **kwargs):
        if not self.isEnabledFor(level):
            return
        # Sanitize the FINAL rendered record (#1846 R-1846-5/6). Drop the
        # contextual channels entirely: traceback channels and ``extra`` all
        # bypass message redaction and can carry a configured value in a
        # formatter-rendered field or a serialized LogRecord dict.
        kwargs.pop("exc_info", None)
        kwargs.pop("stack_info", None)
        kwargs.pop("extra", None)
        values, usable = self._configured_values()
        template = str(msg)
        short = usable and any(len(value) < _MIN_SECRET_VALUE_LEN for value in values)
        if not usable or short:
            # Strict (#1846 R-1846-6/7): under failed collection or a short
            # configured credential NO rendered text can be proven secret-free --
            # reversible encodings (raw/base64/unicode-escape) defeat residual
            # scanning, and a caller-rendered template is not made trustworthy by
            # the presence of a harmless %-arg or by its string shape. Emit the
            # fixed constant ALWAYS, with or without args. The constant carries
            # the "suppressed" marker the test_1846_siblings oracle checks.
            message = _LOG_SUPPRESSED
        else:
            message = redact_secrets(self._render(template, args), values=values)
        # This frame sits outside the logging package, so the record's caller
        # attribution (pathname/lineno/funcName) must skip it explicitly.
        kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
        self.logger.log(level, message, **kwargs)

    @staticmethod
    def _render(template: str, args: tuple) -> str:
        """Render ``template % args`` as logging does, without raising.

        A mismatched template must not turn a log call into a caller-visible
        exception (stdlib logging reports such errors through ``handleError``
        and carries on). The fallback keeps the template, never the
        unrendered arguments, and is still redacted by the caller.
        """
        if not args:
            return template
        # Same single-mapping rule as logging.LogRecord: log("%(k)s", {"k": v}).
        values: object = args[0] if len(args) == 1 and isinstance(args[0], Mapping) and args[0] else args
        try:
            return template % values
        except (TypeError, ValueError, KeyError):
            return f"{template} [log arguments could not be formatted: {len(args)} given]"

    def _configured_values(self):
        """Return ``(values, usable)``. ``usable`` is False only when a bound
        connector's collection failed or returned a non-sequence; the module
        logger (no provider) is usable with key/syntax-only redaction."""
        provider = (self.extra or {}).get("secret_values")
        if provider is None:
            return (), True
        from siege_utilities.connectors._protocol import _SECRET_COLLECTION_FAILED

        # _secret_values is itself fail-closed, but the thunk late-binds a
        # replaceable policy, so a raising provider must also fail closed here
        # rather than crash the log call or fall through to no redaction.
        try:
            values = provider()
        except Exception:
            return (), False
        if values is _SECRET_COLLECTION_FAILED or not isinstance(values, (list, tuple)):
            return (), False
        return values, True


class RefreshOn401:
    """Allow one token renewal per logical request, across transport retries."""

    def __init__(self, refresh: Callable[[], None] | None, unauthorized: Callable | None = None):
        self._refresh = refresh
        self._refreshed = False
        self._unauthorized = unauthorized

    def send(self, send: Callable):
        response = send()
        if self.retry(response):
            response = send()
        return response

    def retry(self, response) -> bool:
        rejected = self._unauthorized(response) if self._unauthorized else response.status_code == 401
        if rejected and self._refresh and not self._refreshed:
            self._refreshed = True
            self._refresh()
            return True
        return False


def request_raw(
    connector, method: str, send: Callable, refresh: Callable | None,
    *, unauthorized: Callable | None = None, retry_uncertain: bool = True,
):
    """Apply the JSON transport's retry and refresh rules to multipart/CSV I/O.

    ``retry_uncertain=False`` is for writes that are unsafe to repeat when the
    outcome is unknown (#1920): a transport failure or 5xx raises
    ``ConnectorError`` without a resend, even for a method that is normally
    retried. Responses that prove the request was not processed keep their
    handling: the single 401 refresh replay, and a resend after a 429 wait.
    """
    import requests

    auth = RefreshOn401(refresh, unauthorized)
    attempts = retry_attempts(method, getattr(connector, "_retry_attempts", 3))
    max_retry_wait = getattr(connector, "_max_retry_wait", 900.0)
    last_failure = "HTTP error"
    for attempt in range(1, attempts + 1):
        try:
            response = auth.send(send)
        except requests.RequestException as exc:
            last_failure = type(exc).__name__
            if not retry_uncertain:
                break
        else:
            if response.status_code in (401, 403):
                raise ConnectorAuthError(f"CRM authentication failed ({response.status_code})")
            if response.status_code == 429:
                error = rate_limit_error(
                    response.headers, "CRM rate limit hit during bulk transfer.",
                    backoff_wait(connector._retry_backoff, attempt, max_retry_wait),
                    max_retry_wait=max_retry_wait,
                )
                if attempt < attempts:
                    continue
                raise error
            if not 500 <= response.status_code < 600:
                return response
            last_failure = f"HTTP {response.status_code}"
            if not retry_uncertain:
                break
        if attempt < attempts:
            time.sleep(backoff_wait(connector._retry_backoff, attempt, max_retry_wait))
    # ``attempt`` counts passes through this retry loop, NOT individual HTTP
    # sends: a single pass can send twice (a 401 triggers one in-pass refresh
    # replay), so the pass count can be lower than the number of requests made
    # (#2003 S4-1). Word it as "transfer pass(es)" so it is not read as a send
    # count.
    raise ConnectorError(
        f"CRM bulk transfer failed after {attempt} transfer "
        f"pass{'' if attempt == 1 else 'es'}: {last_failure}"
    )
