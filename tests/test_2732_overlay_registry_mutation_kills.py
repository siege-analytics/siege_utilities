"""Mutation-kill coverage for ``siege_utilities.geo.overlay_registry``
(#2732, part of #2655).

Two correctness-relevant survivors from the mutation audit:

* ``@abc.abstractmethod`` on ``PlaceHistoryOverlay.name`` / ``.fetch``
  (overlay_registry.py:43, :47) — ``RemoveDecorator`` would let a subclass that
  omits that method be instantiated, silently shipping an overlay missing its
  identity or its data-fetch. These tests pin the abstract contract by asserting
  a subclass that omits exactly one required member cannot be instantiated.
* ``list_overlays`` unions class- and instance-registered names with ``|``
  (overlay_registry.py:151). The ``ReplaceBinaryOperator_BitOr_BitXor`` mutant
  (``^``) silently *drops* any name registered both ways (symmetric difference),
  under-reporting the registry. The test registers one name both ways and
  asserts it is still listed.

(The ``@property`` on the abstract ``name`` (line 42) is triaged as equivalent:
ABC enforcement is carried by the ``@abstractmethod`` on line 43, and concrete
subclasses declare their own property, so removing it changes no behaviour.)
"""

import pytest

from siege_utilities.geo.overlay_registry import (
    OverlayRegistry,
    PlaceHistoryOverlay,
)


class _CompleteOverlay(PlaceHistoryOverlay):
    @property
    def name(self) -> str:
        return "complete"

    def fetch(self, geoid, from_year, to_year, state_fips=None):
        return {"geoid": geoid}


class _MissingFetch(PlaceHistoryOverlay):
    """Implements name but NOT fetch."""

    @property
    def name(self) -> str:
        return "missing_fetch"


class _MissingName(PlaceHistoryOverlay):
    """Implements fetch but NOT name."""

    def fetch(self, geoid, from_year, to_year, state_fips=None):
        return {}


def test_overlay_missing_fetch_cannot_instantiate():
    """Kills RemoveDecorator on ``@abc.abstractmethod`` for ``fetch`` (line 47):
    without it, ``_MissingFetch`` would instantiate."""
    with pytest.raises(TypeError):
        _MissingFetch()


def test_overlay_missing_name_cannot_instantiate():
    """Kills RemoveDecorator on ``@abc.abstractmethod`` for ``name`` (line 43):
    without it, ``_MissingName`` would instantiate."""
    with pytest.raises(TypeError):
        _MissingName()


def test_complete_overlay_instantiates():
    """A subclass implementing both required members must instantiate (guards
    the above against becoming vacuous)."""
    inst = _CompleteOverlay()
    assert inst.name == "complete"
    assert inst.fetch("48", 2010, 2020) == {"geoid": "48"}


def test_list_overlays_unions_class_and_instance_names():
    """Kills ``|`` → ``^`` in ``list_overlays`` (line 151): a name registered
    both as a class and as an instance must still be listed once, not dropped by
    symmetric difference."""
    reg = OverlayRegistry()

    @reg.register("dup")
    class _Dup(PlaceHistoryOverlay):
        @property
        def name(self) -> str:
            return "dup"

        def fetch(self, geoid, from_year, to_year, state_fips=None):
            return {}

    reg.register_instance("dup", _CompleteOverlay())
    reg.register_instance("inst_only", _CompleteOverlay())

    names = reg.list_overlays()
    assert "dup" in names, "a name registered both ways must not be dropped"
    assert "inst_only" in names
    assert names.count("dup") == 1  # de-duplicated by the set union
