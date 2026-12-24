"""Optional parquet-engine handling for geo caches and stores (#2006).

The ``[geo]`` extra installs no parquet engine (pyarrow or fastparquet), so a
bare ``pd.read_parquet`` / ``DataFrame.to_parquet`` raises ``ImportError`` on a
``[geo]``-only install. #1994 fixed the crosswalk cache; this centralises the
same policy for the remaining paths:

- **cache** paths treat a missing engine as a cache miss (one warning, return
  ``None``) so a missing optional engine never turns into a failed fetch;
- **store** paths raise a named :class:`ParquetEngineMissing` that says which
  extra to install, because losing persisted data silently is worse.

Only a genuinely missing engine is special-cased: pandas/geopandas raise
``ImportError`` ("Unable to find a usable engine") in that case. Any other error
(corrupt file, I/O) propagates unchanged.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

_INSTALL_HINT = (
    "no parquet engine is installed; install pyarrow or fastparquet "
    "(e.g. `pip install pyarrow`) to read or write parquet"
)


class ParquetEngineMissing(ImportError):
    """A store path needs a parquet engine but none is installed (#2006)."""


def read_cache_or_miss(reader: Callable[..., Any], *args: Any, what: str = "parquet cache", **kwargs: Any) -> Optional[Any]:
    """Return ``reader(*args, **kwargs)``, or ``None`` (a cache miss) when no
    parquet engine is installed, logging one warning. A missing optional engine
    must never fail a fetch — the caller re-derives the data (#2006/#1994)."""
    try:
        return reader(*args, **kwargs)
    except ImportError as exc:  # pandas/geopandas: "Unable to find a usable engine"
        log.warning(
            "%s unavailable: %s — treating as a cache miss and re-deriving the data",
            what,
            exc,
        )
        return None


def require_engine(op: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Return ``op(*args, **kwargs)``, converting a missing-parquet-engine
    ``ImportError`` into a named :class:`ParquetEngineMissing` that states the
    fix. Store reads/writes must fail loudly, not silently drop data (#2006)."""
    try:
        return op(*args, **kwargs)
    except ParquetEngineMissing:
        raise
    except ImportError as exc:
        raise ParquetEngineMissing(f"{_INSTALL_HINT}: {exc}") from exc


def parquet_engine_available() -> bool:
    """True if a parquet engine (pyarrow or fastparquet) can be imported. Used
    by cache writers to skip persisting (not fail) when none is installed, so
    the engine is checked before entering an atomic-write context that would
    otherwise publish an empty file (#2006)."""
    try:
        import pyarrow  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import fastparquet  # noqa: F401
        return True
    except ImportError:
        return False


def ensure_parquet_engine() -> None:
    """Raise :class:`ParquetEngineMissing` now if no parquet engine is
    installed, so a store configured for parquet fails fast with a named,
    actionable error rather than deep inside a later read/write (#2006)."""
    if not parquet_engine_available():
        raise ParquetEngineMissing(_INSTALL_HINT)


def write_cache_or_skip(writer: Callable[..., Any], *args: Any, what: str = "parquet cache", **kwargs: Any) -> bool:
    """Call ``writer(*args, **kwargs)`` to populate a cache; if no parquet
    engine is installed, warn once and skip the write (return ``False``) rather
    than fail the operation whose result is already in hand (#2006)."""
    try:
        writer(*args, **kwargs)
        return True
    except ImportError as exc:
        log.warning(
            "%s write skipped: %s — install pyarrow/fastparquet to persist the cache",
            what,
            exc,
        )
        return False
