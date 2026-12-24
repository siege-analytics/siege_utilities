"""Dependency-free survey exception types (#2295).

These exceptions are plain ``ValueError``/``RuntimeError`` subclasses a caller
catches around survey operations, but each lived in a module that imports
pandas/numpy (and, for ``waves``, the heavy crosstab builder) at module top, so
none could be named on a minimal install. Collected here (stdlib-only) and
re-exported from their origin modules unchanged. See the ``geo.geocoding_errors``
/ ``core._redaction`` leaf-module precedents.
"""

from __future__ import annotations

__all__ = [
    "CrosstabInputError",
    "SignificanceError",
    "WavesError",
    "WeightingConvergenceError",
]


class SignificanceError(RuntimeError):
    """Raised when significance testing cannot complete on the given chain."""


class WavesError(ValueError):
    """Raised when a WaveSet operation is given incomplete or mismatched data."""


class WeightingConvergenceError(RuntimeError):
    """Raised when weightipy fails to converge within max_iterations."""


class CrosstabInputError(ValueError):
    """Raised when build_chain receives an empty or schema-incompatible DataFrame.

    Distinct from a successful Chain that happens to contain no rows
    (e.g., every category was filtered out downstream). This signals
    the caller fed in something the builder cannot work with at all --
    typically an upstream filter that returned nothing, or a column
    name typo.
    """
