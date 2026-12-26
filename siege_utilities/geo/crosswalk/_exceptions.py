"""Dependency-free crosswalk exception types.

These live in a leaf module that imports only the standard library so that a
caller can ``except CrosswalkUnavailable`` (or otherwise name the type) without
installing the ``[data]``/``[geo]`` extras. The heavy modules
(``crosswalk_client``, ``crosswalk_processor``) import the exception from here;
the exception never imports them. See #2074 / #2266 (core-vs-extras import
hygiene): a public exception type must not be trapped behind an optional
dependency's module-top import.
"""

from __future__ import annotations

__all__ = ["CrosswalkUnavailable"]


# 9.0 (#2594): join the SiegeError hierarchy so `except SiegeError` catches geo failures.
from siege_utilities.exceptions import SiegeGeoError  # noqa: E402


class CrosswalkUnavailable(SiegeGeoError, ValueError):
    """No crosswalk is configured for the requested years or geography.

    Remains a ValueError for existing callers, while allowing alignment to
    distinguish missing crosswalk coverage from corrupt data or processing bugs.
    Download and parsing errors are not availability signals.
    """
