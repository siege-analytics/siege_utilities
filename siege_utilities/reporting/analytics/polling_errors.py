"""Dependency-free polling-analysis exception (#2295).

``PollingAnalysisError`` is a plain ``RuntimeError`` subclass a caller catches
around polling analysis. It lived in ``polling_analyzer``, which imports pandas
and the matplotlib-backed chart helpers at module top, so it could not be named
on a minimal install. Defined here (stdlib-only) and re-exported from
``polling_analyzer`` unchanged. See the ``geo.geocoding_errors`` precedent.
"""

from __future__ import annotations

__all__ = ["PollingAnalysisError"]


class PollingAnalysisError(RuntimeError):
    """Raised when polling analysis cannot complete due to bad input or config."""
