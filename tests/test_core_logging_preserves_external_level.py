"""Regression: get_logger() must not clobber an externally-set level.

A later ``get_logger()`` (e.g. the one inside a library function that emits a
warning) used to re-run the library-default setup and reset the siege logger to
``NOTSET`` on every call. Under a host root raised above WARNING -- the test
suite pins the root at CRITICAL -- a ``NOTSET`` siege logger inherits CRITICAL
and drops its own WARNING records *before emission*, so ``caplog`` (and any host
handler) captured nothing. That silently voided warning-capture assertions
across the suite (surfaced via ``test_2059_keep_backup``).

The library default (NullHandler + ``propagate=True``, level left at the
logger's own ``NOTSET`` default) is now established only on first init and never
re-applied, so a level set by the host or by ``caplog.set_level`` survives a
subsequent ``get_logger()``.
"""

import logging

from siege_utilities.core.logging import get_logger, log_warning


def test_get_logger_does_not_reset_caplog_level_under_critical_root(caplog):
    root = logging.getLogger()
    prev_root_level = root.level
    root.setLevel(logging.CRITICAL)  # mirror the suite's quiet root
    try:
        # Raise the siege logger to WARNING, as a capture-oriented test does.
        caplog.set_level(logging.WARNING, logger="siege_utilities")
        # A later get_logger() (what a library emit path does) must NOT reset
        # the level back to NOTSET.
        fetched = get_logger("siege_utilities")
        assert fetched.level == logging.WARNING, (
            f"get_logger clobbered the level to {fetched.level}"
        )
        log_warning("sentinel warning for capture")
        messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        assert any("sentinel warning for capture" in m for m in messages), messages
    finally:
        root.setLevel(prev_root_level)


def test_first_init_keeps_propagate_true_and_nullhandler():
    """The library-default invariants (#1548) still hold on first init."""
    logger = get_logger("siege_utilities.__regression_probe__")
    assert logger.propagate is True
    assert any(
        isinstance(h, logging.NullHandler) for h in logger.handlers
    ), [type(h).__name__ for h in logger.handlers]
