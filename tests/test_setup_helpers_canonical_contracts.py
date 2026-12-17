"""Root-import behavioral contracts for canonical setup helpers.

configure_shared_logging and create_default_profiles are canonical
(root-registered) public symbols the per-symbol coverage scanner (epic #1199)
reported as direct_coverage=False. Exercise them through the root
``siege_utilities`` namespace with real behavioral assertions.
"""

import logging

import siege_utilities.core.logging as core_logging
from siege_utilities import configure_shared_logging
from siege_utilities import create_default_profiles
from siege_utilities import log_warning


def test_configure_shared_logging_writes_records_to_file(tmp_path):
    log_file = tmp_path / "app.log"
    siege_logger = logging.getLogger("siege_utilities")
    root_logger = logging.getLogger()
    saved_siege = (list(siege_logger.handlers), siege_logger.level)
    saved_root = (list(root_logger.handlers), root_logger.level)
    saved_shared_config = core_logging._logger_manager._shared_config
    try:
        result = configure_shared_logging(
            log_file_path=str(log_file), level="DEBUG"
        )
        # Documented return type is None; the effect is configuration.
        assert result is None
        log_warning("setup-contract-marker")
        for handler in siege_logger.handlers + root_logger.handlers:
            handler.flush()
        assert log_file.exists()
        assert "setup-contract-marker" in log_file.read_text(encoding="utf-8")
    finally:
        # The library's LoggerManager caches every logger it configured and
        # keeps the shared config. Resetting only the stdlib logger below
        # leaves a cached logger at NOTSET with no handlers, which silences
        # every later library record under a CRITICAL root (#2055). Drop the
        # cache and restore the config so the next get_logger() configures
        # the logger again.
        core_logging.cleanup_all_loggers()
        core_logging._logger_manager._shared_config = saved_shared_config
        # Restore global logging state so this test does not leak handlers.
        for handler in list(siege_logger.handlers):
            if handler not in saved_siege[0]:
                handler.close()
        siege_logger.handlers = saved_siege[0]
        siege_logger.setLevel(saved_siege[1])
        for handler in list(root_logger.handlers):
            if handler not in saved_root[0]:
                handler.close()
        root_logger.handlers = saved_root[0]
        root_logger.setLevel(saved_root[1])


def test_create_default_profiles_returns_and_writes_profiles(tmp_path):
    user, clients = create_default_profiles(profile_location=tmp_path)

    assert type(user).__name__ == "UserProfile"
    assert isinstance(clients, list)
    assert clients  # at least one default client profile

    written = {p.name for p in tmp_path.rglob("*.yaml")}
    # The user profile plus one file per client profile are written to disk.
    assert "default.yaml" in written
    assert len(written) == 1 + len(clients)


def test_shared_logging_contract_test_leaves_the_library_logger_usable(tmp_path):
    """#2055: the test above must not leave the library logger silenced."""
    manager = core_logging._logger_manager
    siege_logger = logging.getLogger("siege_utilities")
    saved = (
        manager._shared_config, manager._default_name,
        list(siege_logger.handlers), siege_logger.level,
    )
    try:
        # The state that exposed the leak: nothing configured yet.
        core_logging.cleanup_all_loggers()
        manager._shared_config = None
        manager._default_name = "siege_utilities"
        siege_logger.handlers = []
        siege_logger.setLevel(logging.NOTSET)

        test_configure_shared_logging_writes_records_to_file(tmp_path)

        assert manager._shared_config is None
        emitter = core_logging.get_logger()
        # Library-safe contract (#1548): a default logger is not silenced, but it
        # no longer forces its own non-NOTSET level. "Usable / not silenced"
        # means it has a handler AND a record can reach one — either it
        # propagates to the host's root handlers, or it carries its own real
        # (non-Null) handler. (The old `level != NOTSET` proxy no longer holds:
        # an unconfigured library logger is correctly NOTSET and defers to root.)
        assert emitter.handlers
        assert emitter.propagate or any(
            not isinstance(h, logging.NullHandler) for h in emitter.handlers
        )
    finally:
        core_logging.cleanup_all_loggers()
        manager._shared_config, manager._default_name = saved[0], saved[1]
        siege_logger.handlers = saved[2]
        siege_logger.setLevel(saved[3])
