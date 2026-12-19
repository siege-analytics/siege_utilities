"""The autouse logger-isolation fixture restores siege_utilities logger state (#2055).

A test that leaves the shared ``siege_utilities`` logger at a changed level, with
a changed handler set, or under a renamed LoggerManager default name silences
later library records under the suite's CRITICAL root, making no-echo / no-secret
assertions in other tests pass vacuously. The autouse fixture in conftest.py
restores that state after every test; these tests pin that it does.
"""
import logging

import siege_utilities.core.logging as sl


def _snapshot():
    logger = logging.getLogger("siege_utilities")
    return logger.level, tuple(logger.handlers), sl._logger_manager._default_name


def test_isolation_context_manager_restores_level_handlers_and_name(siege_logger_isolation):
    before = _snapshot()
    with siege_logger_isolation():
        logger = logging.getLogger("siege_utilities")
        logger.setLevel(logging.CRITICAL)
        logger.addHandler(logging.NullHandler())
        sl._logger_manager._default_name = "siege_utilities_mutated_2055"
        # Really mutated inside the block (otherwise the restore assertion is vacuous).
        assert _snapshot() != before
    # Restored on exit — break _restore_siege_logger and this fails.
    assert _snapshot() == before


def test_logger_isolation_guard_is_autouse(request):
    # The restore fixture must apply to every test without being requested; if
    # the autouse wiring is dropped, this check goes red.
    assert "_guard_siege_logger_state" in request.fixturenames
