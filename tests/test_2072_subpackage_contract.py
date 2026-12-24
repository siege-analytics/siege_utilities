"""Regression tests for #2072.

The public API contract compare used to build manifests for the top-level
``siege_utilities`` package only, so names added to or removed from a
subpackage's public surface (e.g. ``siege_utilities.geo``) were invisible and
a patch-level release could not be failed by them.

These tests pin that the generator now merges tracked subpackages under
``<subpackage>:<name>`` keys, and that a subpackage addition is both reported
as an addition and fails a patch-level release impact.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

CONTRACTS = Path(__file__).resolve().parents[1] / "scripts" / "contracts"
GENERATE_SCRIPT = CONTRACTS / "generate_public_api_contract.py"
COMPARE_SCRIPT = CONTRACTS / "compare_public_api_contracts.py"


def _load(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gen():
    return _load("gen_contract_2072", GENERATE_SCRIPT)


@pytest.fixture(scope="module")
def cmp():
    return _load("cmp_contract_2072", COMPARE_SCRIPT)


class TestGeneratorMergesSubpackages:
    def test_geo_is_tracked_by_default(self, gen):
        assert "geo" in gen._TRACKED_SUBPACKAGES

    def test_combined_contract_includes_geo_prefixed_names(self, gen):
        contract = gen.build_combined_contract("siege_utilities", "siege-utilities")
        geo_keys = [k for k in contract["symbols"] if k.startswith("geo:")]
        assert geo_keys, "no geo-prefixed symbols were merged in"
        assert contract["tracked_subpackages"].get("geo") is True
        # A known geo re-export must be present under the namespaced key.
        assert "geo:CrosswalkUnavailable" in contract["symbols"]

    def test_top_level_only_build_does_not_see_subpackage_names(self, gen):
        # The pre-#2072 behaviour: build_contract on the top-level package alone
        # never records a geo:-prefixed name, which is exactly why subpackage
        # changes were invisible.
        top = gen.build_contract("siege_utilities", "siege-utilities")
        assert not any(k.startswith("geo:") for k in top["symbols"])


class TestSubpackageAdditionIsGated:
    def _contract(self, symbols):
        return {"package": "siege_utilities", "package_version": "x.y.z",
                "symbols": symbols}

    def test_added_geo_name_is_reported_and_fails_patch(self, cmp):
        baseline = self._contract({
            "top_fn": {"kind": "function", "signature": "()"},
            "geo:Existing": {"kind": "class", "signature": None},
        })
        candidate = self._contract({
            "top_fn": {"kind": "function", "signature": "()"},
            "geo:Existing": {"kind": "class", "signature": None},
            # A new public name added to siege_utilities.geo.__all__:
            "geo:NewThing": {"kind": "class", "signature": None},
        })

        diff = cmp.diff_contracts(baseline, candidate)
        # Falsifier from the issue: the addition must be seen (it previously
        # was not), so this set is non-empty.
        assert "geo:NewThing" in diff.added_symbols

        ok, errors = cmp.evaluate(diff, "patch")
        assert not ok
        assert any("cannot add symbols" in e for e in errors)

    def test_added_geo_name_allowed_under_minor(self, cmp):
        baseline = self._contract({"geo:Existing": {"kind": "class", "signature": None}})
        candidate = self._contract({
            "geo:Existing": {"kind": "class", "signature": None},
            "geo:NewThing": {"kind": "class", "signature": None},
        })
        diff = cmp.diff_contracts(baseline, candidate)
        ok, errors = cmp.evaluate(diff, "minor")
        assert ok, errors


class TestStaticSignatureDictBranch:
    """#2072: static_signature must DISTINGUISH a dict-literal lazy registry
    (scan its keys) from a plain module-level dict CONSTANT (emit
    constant[Dict], do NOT scan). Conflating them is the bug that dropped
    SAMPLE_DATASETS's static sig and mis-graded it unverified in the shared
    contract gate. Tamper both directions."""

    def _pkg(self, tmp_path):
        pkg = tmp_path / "minipkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(
            "CONST_MAP = {'alpha': 1, 'beta': 2}\n"      # plain constant dict
            "_LAZY_IMPORTS = {'widget': '._impl'}\n",    # string-form lazy registry
            encoding="utf-8",
        )
        (pkg / "_impl.py").write_text(
            "def widget(a, b=3):\n    return a\n", encoding="utf-8")
        return pkg

    def test_constant_dict_emits_constant_not_keyscanned(self, gen, tmp_path):
        # (b) a plain constant dict whose NAME matches the attr -> constant[Dict];
        # its keys ('alpha'/'beta') must NOT be treated as a registry.
        sig = gen.static_signature(self._pkg(tmp_path), "minipkg", "", "CONST_MAP")
        assert sig == "constant[Dict]"

    def test_registry_dict_is_key_scanned_and_followed(self, gen, tmp_path):
        # (a) a genuine registry dict -> the entry for `attr` is followed to the
        # impl module and its real signature resolved.
        sig = gen.static_signature(self._pkg(tmp_path), "minipkg", "", "widget")
        assert sig == "(a, b=3)"
