"""Regression tests for #1548 — core.logging must behave as a library.

One test per probe line in the issue: no duplicate output, no DEBUG leak to the
host root handlers, host-attached handlers are not wiped, init_logger(level=) is
honoured, temporary_logging_config reconfigures existing loggers and restores
them, and parse_log_level validates level names.
"""

import logging

import pytest

import siege_utilities.core.logging as cl
from siege_utilities.core.logging import (
    LoggingConfig,
    get_logger,
    init_logger,
    parse_log_level,
    temporary_logging_config,
)

_NAMES = (
    "siege_1548_dup", "siege_1548_host", "siege_1548_init",
    "siege_1548_temp", "siege_1548_temp_inner",
)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.NOTSET)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def reset_logging():
    root = logging.getLogger()
    root_handlers, root_level = root.handlers[:], root.level
    mgr = cl._logger_manager
    saved_loggers, saved_shared = dict(mgr._loggers), mgr._shared_config
    states = {
        n: (logging.getLogger(n).handlers[:], logging.getLogger(n).level,
            logging.getLogger(n).propagate)
        for n in _NAMES
    }
    try:
        yield
    finally:
        root.handlers[:] = root_handlers
        root.setLevel(root_level)
        mgr._loggers.clear()
        mgr._loggers.update(saved_loggers)
        mgr._shared_config = saved_shared
        for n, (h, lvl, prop) in states.items():
            lg = logging.getLogger(n)
            lg.handlers[:] = h
            lg.setLevel(lvl)
            lg.propagate = prop


def test_no_duplicate_output_default_logger(reset_logging):
    root = logging.getLogger()
    cap = _Capture()
    root.addHandler(cap)
    root.setLevel(logging.WARNING)

    lg = get_logger("siege_1548_dup")
    # The library logger attaches no console handler of its own (only a
    # NullHandler) and keeps propagating, so the record is emitted once (by the
    # host root), not twice.
    assert [h for h in lg.handlers if not isinstance(h, logging.NullHandler)
            and getattr(h, "_siege_managed", False)] == []
    assert lg.propagate is True

    lg.warning("hello")
    seen = [r for r in cap.records if r.name == "siege_1548_dup"]
    assert len(seen) == 1


def test_no_debug_leak_to_root_handlers(reset_logging):
    root = logging.getLogger()
    cap = _Capture()
    root.addHandler(cap)
    root.setLevel(logging.WARNING)

    lg = get_logger("siege_1548_dup")
    lg.debug("dbg-should-not-leak")
    assert [r for r in cap.records if r.levelno == logging.DEBUG] == []


def test_get_logger_does_not_wipe_host_handlers(reset_logging):
    host_logger = logging.getLogger("siege_1548_host")
    marker = _Capture()
    host_logger.addHandler(marker)

    lg = get_logger("siege_1548_host")
    assert marker in lg.handlers


def test_init_logger_honours_level(reset_logging):
    lg = init_logger("siege_1548_init", level="DEBUG")
    assert lg.level == logging.DEBUG
    # The console handler it attaches is at DEBUG, not the old hard-coded INFO.
    siege_consoles = [
        h for h in lg.handlers
        if getattr(h, "_siege_managed", False) and isinstance(h, logging.StreamHandler)
        and not isinstance(h, logging.NullHandler)
    ]
    assert siege_consoles and all(h.level == logging.DEBUG for h in siege_consoles)


def test_temporary_logging_config_applies_to_existing_and_restores(reset_logging):
    lg = get_logger("siege_1548_temp")
    before_propagate = lg.propagate
    before_handlers = lg.handlers[:]

    with temporary_logging_config(LoggingConfig(log_to_console=True, console_level="ERROR")):
        # An already-existing logger is reconfigured inside the block: siege
        # attaches its own console handler. (propagate stays True — see the
        # module: forcing it False would break caplog for child loggers.)
        assert any(
            getattr(h, "_siege_managed", False) and isinstance(h, logging.StreamHandler)
            and not isinstance(h, logging.NullHandler)
            for h in lg.handlers
        )

    # Restored on exit.
    assert lg.propagate == before_propagate
    assert lg.handlers == before_handlers


@pytest.mark.parametrize("good,expected", [
    ("DEBUG", logging.DEBUG), ("info", logging.INFO), ("WARNING", logging.WARNING),
    (logging.ERROR, logging.ERROR),
])
def test_parse_log_level_accepts_valid(good, expected):
    assert parse_log_level(good) == expected


@pytest.mark.parametrize("bad", ["BASIC_FORMAT", "debg", "Logger", "INVALID", None, True])
def test_parse_log_level_rejects_unknown(bad):
    with pytest.raises(ValueError):
        parse_log_level(bad)
