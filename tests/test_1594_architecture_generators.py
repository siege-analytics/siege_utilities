"""Regressions for siege#1594 — packaging generators.

The generators used to:
  * skip the common ``setuptools.setup(...)`` attribute call form (only the
    bare ``setup(...)`` name was matched), so dependencies/metadata came out
    empty; and
  * open the output file in ``'w'`` before any content was known, truncating a
    pre-existing requirements.txt to 0 bytes while still returning ``True``; and
  * interpolate metadata straight into ``"..."``, producing invalid TOML when a
    value (e.g. the description) contained a double quote.
"""

import tomllib
from pathlib import Path

from siege_utilities.development import architecture
from siege_utilities.development.architecture import (
    generate_poetry_toml,
    generate_pyproject_toml,
    generate_requirements_txt,
)

# The common attribute-call form `setuptools.setup(...)` with a description
# that contains a double quote (which naive interpolation breaks on).
SETUPTOOLS_FORM = (
    "import setuptools\n"
    "setuptools.setup(\n"
    "    name='demo-pkg',\n"
    "    version='2.0.1',\n"
    "    description='A \"great\" package',\n"
    "    install_requires=['requests>=2.28', 'click'],\n"
    ")\n"
)


def _write_setup(tmp_path: Path, body: str) -> str:
    p = tmp_path / "setup.py"
    p.write_text(body)
    return str(p)


class TestRequirementsNotTruncated:
    def test_setuptools_form_extracts_dependencies(self, tmp_path):
        setup_py = _write_setup(tmp_path, SETUPTOOLS_FORM)
        out = tmp_path / "requirements.txt"
        assert generate_requirements_txt(setup_py, str(out)) is True
        lines = out.read_text().split()
        assert "requests>=2.28" in lines
        assert "click" in lines

    def test_preexisting_requirements_not_zeroed(self, tmp_path):
        """A pre-existing requirements.txt must survive, not become 0 bytes."""
        setup_py = _write_setup(tmp_path, SETUPTOOLS_FORM)
        out = tmp_path / "requirements.txt"
        out.write_text("requests>=2.28\nclick\n")
        before = out.stat().st_size
        assert before > 0

        assert generate_requirements_txt(setup_py, str(out)) is True

        after = out.stat().st_size
        assert after > 0, "requirements.txt was destructively truncated to 0 bytes"
        assert "requests>=2.28" in out.read_text()

    def test_write_failure_leaves_existing_file_intact(self, tmp_path, monkeypatch):
        """A failure during the write must not clobber the existing file.

        With in-place ``open(path, 'w')`` the target is truncated before any new
        content is committed; the atomic temp-file + replace path leaves it
        untouched when the commit step fails.
        """
        setup_py = _write_setup(tmp_path, SETUPTOOLS_FORM)
        out = tmp_path / "requirements.txt"
        out.write_text("ORIGINAL>=1.0\n")

        def boom(*a, **k):
            raise OSError("simulated commit failure")

        monkeypatch.setattr(architecture.os, "replace", boom)
        # The failure is reported, and the original content survives verbatim.
        assert generate_requirements_txt(setup_py, str(out)) is False
        assert out.read_text() == "ORIGINAL>=1.0\n"


class TestTomlValidOnQuotedDescription:
    def test_pyproject_parses_with_quoted_description(self, tmp_path):
        setup_py = _write_setup(tmp_path, SETUPTOOLS_FORM)
        out = tmp_path / "pyproject.toml"
        assert generate_pyproject_toml(setup_py, str(out)) is True
        parsed = tomllib.loads(out.read_text())  # must not raise
        assert parsed["project"]["name"] == "demo-pkg"
        assert parsed["project"]["description"] == 'A "great" package'
        assert "requests>=2.28" in parsed["project"]["dependencies"]

    def test_poetry_description_line_is_valid_toml(self, tmp_path):
        # The poetry dependency table uses a separate (pre-existing) layout, so
        # parse only the description key/value — the line #1594 made invalid.
        setup_py = _write_setup(tmp_path, SETUPTOOLS_FORM)
        out = tmp_path / "pyproject.toml"
        assert generate_poetry_toml(setup_py, str(out)) is True
        desc_lines = [ln for ln in out.read_text().splitlines()
                      if ln.startswith("description = ")]
        assert len(desc_lines) == 1
        parsed = tomllib.loads(desc_lines[0])  # must not raise
        assert parsed["description"] == 'A "great" package'
