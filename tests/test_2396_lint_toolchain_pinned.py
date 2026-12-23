"""#2396: the lint toolchain must be EXACT-pinned, and the two places flake8 is
installed must agree, so local verification and CI resolve the same artifact.

The lint gates (`flake8 --select=E9,F63,F7,F82` and the four-phase ratchet) are
the only live lint/type toolchain in CI. They were floored (`flake8>=3.8.0` in
pyproject, bare `pip install flake8` in the lint-ratchet job), so each CI run
resolved whatever flake8 was newest — a moving target that can red a build that
was green locally. This guard asserts both installers exact-pin flake8 and pin
the SAME version, so parity cannot silently drift back to a floor.

(ruff/mypy are intentionally not asserted here: neither is wired as a CI gate or
even installed, so there is nothing to pin for parity — see #2396 / PR notes.)
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"

# A floor or compatible-release specifier is NOT a pin.
_EXACT = re.compile(r"^flake8==(?P<v>\d+\.\d+(?:\.\d+)?)$")


def _pyproject_flake8_spec() -> str:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    # flake8 lives in the `dev` optional-dependencies group.
    specs = [
        s
        for group in data["project"]["optional-dependencies"].values()
        for s in group
        if re.match(r"^flake8\b", s.strip())
    ]
    assert len(specs) == 1, f"expected exactly one flake8 dependency, found {specs!r}"
    return specs[0].strip()


def _ci_pip_flake8_version() -> str:
    text = CI_YML.read_text(encoding="utf-8")
    matches = re.findall(r"pip install\s+flake8(==[\d.]+)?", text)
    assert matches, "the lint-ratchet job must `pip install flake8`"
    # Every pip-installed flake8 must carry an exact pin.
    versions = set()
    for suffix in matches:
        assert suffix.startswith("=="), (
            "the lint-ratchet job pip-installs flake8 without an exact `==` pin — "
            "CI would resolve a moving target (#2396)"
        )
        versions.add(suffix[2:])
    assert len(versions) == 1, f"conflicting flake8 pins in ci.yml: {versions}"
    return versions.pop()


def test_pyproject_flake8_is_exact_pinned() -> None:
    spec = _pyproject_flake8_spec()
    assert _EXACT.match(spec), (
        f"pyproject pins flake8 as {spec!r}; it must be exact (flake8==X.Y.Z) so "
        f"`uv run flake8` is deterministic across CI runs (#2396)"
    )


def test_ci_and_pyproject_pin_the_same_flake8() -> None:
    pyproject_version = _EXACT.match(_pyproject_flake8_spec()).group("v")
    ci_version = _ci_pip_flake8_version()
    assert pyproject_version == ci_version, (
        f"flake8 pins disagree: pyproject=={pyproject_version} but ci.yml=={ci_version}. "
        f"The lint-ratchet job (pip) and the syntax/test lanes (uv) would validate against "
        f"DIFFERENT flake8 versions — the exact parity #2396 fixes."
    )
