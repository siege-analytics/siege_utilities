"""Packaging regressions for optional CRM dependencies (#1449)."""

import ast
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[1]


def _project() -> dict:
    return tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]


def test_msal_is_declared_in_an_extra_with_a_lower_bound():
    requirements = [
        Requirement(spec)
        for specs in _project()["optional-dependencies"].values()
        for spec in specs
        if canonicalize_name(Requirement(spec).name) == "msal"
    ]
    assert requirements, "msal is missing from every pyproject.toml extra"
    for requirement in requirements:
        assert any(
            spec.operator in {">=", ">", "~="} for spec in requirement.specifier
        ), f"{requirement} must declare a lower version bound"
        # refresh_access_token() calls remove_tokens_for_client(), which MSAL
        # Python first ships in 1.27.0.
        assert not requirement.specifier.contains("1.26.0"), (
            f"{requirement} admits an MSAL release without remove_tokens_for_client"
        )


def test_crm_extra_is_complete_and_included_in_all():
    extras = _project()["optional-dependencies"]
    crm = extras["crm"]
    assert {"msal", "pandas"} <= {
        canonicalize_name(Requirement(spec).name) for spec in crm
    }
    assert set(crm) <= set(extras["all"])


def test_connector_non_core_imports_are_declared_in_extras():
    project = _project()
    core = {
        canonicalize_name(Requirement(spec).name)
        for spec in project["dependencies"]
    }
    optional = {
        canonicalize_name(Requirement(spec).name)
        for specs in project["optional-dependencies"].values()
        for spec in specs
    }
    # CRM imports currently share their distribution names. Core requests
    # and pydantic need no extra; pandas and msal do. Inspect source so this
    # contract also runs when optional dependencies are not installed.
    for path in sorted((REPO_ROOT / "siege_utilities" / "connectors").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imports.add(node.module.split(".")[0])
        for name in imports - sys.stdlib_module_names - {"siege_utilities"}:
            dependency = canonicalize_name(name)
            if dependency not in core:
                assert dependency in optional, (
                    f"{path.name} imports {name}, but no extra declares it"
                )


def test_installed_msal_exposes_the_apis_the_dynamics_connector_uses():
    """Runtime floor guard (#2031).

    The static checks above assert what ``pyproject.toml`` *declares*; they
    pass regardless of which msal is actually installed. This one exercises the
    *installed* msal: ``DynamicsConnector`` calls ``remove_tokens_for_client``
    (refresh_access_token), which MSAL Python first ships in 1.27.0, alongside
    ``acquire_token_for_client`` (confidential) and
    ``acquire_token_by_username_password`` (public). An msal below the declared
    ``>=1.27.0`` floor would satisfy every declaration check yet break at
    runtime, so without this the floor is declared but never exercised. The
    ``msal floor (1.27.x)`` CI lane installs msal==1.27.0 and runs this, which
    fails loudly if the floor is ever lowered below an msal that ships these.
    """
    msal = pytest.importorskip("msal")
    # Each class is mapped to only the APIs the connector calls on *that* class:
    # the confidential (client_secret) app evicts cached app tokens with
    # remove_tokens_for_client before re-acquiring (dynamics.refresh_access_token
    # / _auth_client_credentials); the public (username/password) app uses
    # acquire_token_by_username_password. remove_tokens_for_client is a
    # confidential-only method, so it is asserted only there.
    required = {
        "ConfidentialClientApplication": (
            "acquire_token_for_client",
            "remove_tokens_for_client",
        ),
        "PublicClientApplication": (
            "acquire_token_by_username_password",
        ),
    }
    missing = [
        f"{cls_name}.{api}"
        for cls_name, apis in required.items()
        for api in apis
        if not callable(getattr(getattr(msal, cls_name), api, None))
    ]
    assert not missing, (
        "installed msal "
        f"{getattr(msal, '__version__', '?')} is missing APIs the Dynamics "
        f"connector depends on: {missing}. The declared crm/all floor "
        "(msal>=1.27.0) is not satisfied by the installed msal."
    )


@pytest.mark.parametrize("missing", ["MSAL_AVAILABLE", "REQUESTS_AVAILABLE"])
def test_dynamics_missing_dependency_names_crm_extra(monkeypatch, missing):
    pytest.importorskip("pandas")
    import siege_utilities.connectors.dynamics as dynamics

    monkeypatch.setattr(dynamics, "REQUESTS_AVAILABLE", True)
    monkeypatch.setattr(dynamics, "MSAL_AVAILABLE", True)
    monkeypatch.setattr(dynamics, missing, False)
    with pytest.raises(ImportError, match=r"pip install 'siege-utilities\[crm\]'"):
        dynamics.DynamicsConnector(
            environment_url="https://example.crm.dynamics.com",
            tenant_id="tenant",
            client_id="client",
        )
