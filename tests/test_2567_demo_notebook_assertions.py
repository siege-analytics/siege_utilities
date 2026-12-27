"""Pin the real assertions added to the git + config demo notebooks (#2567).

#2539's completeness tally flagged git/repo_analysis, foundations/01_configuration
and config/credential_management as governed notebooks with ZERO real
assertions — they demonstrated capabilities but asserted no outcomes. #2567
added deterministic outcome assertions. These static guards keep them from
decaying back into "it ran" demos: each guards that the notebook's code cells
still contain the specific outcome assertions, mirroring the #2539
``*_notebook_truth`` discipline. The assertions themselves execute in the pure
notebook-execution lane; this file guards they stay present.
"""
from __future__ import annotations

from pathlib import Path

import nbformat
import pytest

NOTEBOOKS = Path(__file__).resolve().parents[1] / "notebooks"


def _code(rel: str) -> str:
    path = NOTEBOOKS / rel
    if not path.exists():
        pytest.skip(f"{rel} not present")
    nb = nbformat.read(path, as_version=4)
    nbformat.validate(nb)
    return "\n".join(c.source for c in nb.cells if c.cell_type == "code")


class TestRepoAnalysisAsserts:
    @pytest.fixture(scope="class")
    def src(self) -> str:
        return _code("git/repo_analysis.ipynb")

    def test_status_outcome_asserted(self, src: str) -> None:
        assert 'status["current_branch"] == "demo/change"' in src
        assert 'status["working_directory_clean"] is True' in src
        assert 'status["total_changes"] == 0' in src

    def test_commit_categorization_asserted(self, src: str) -> None:
        assert "len(commits) == 3" in src
        assert '{"features": 1, "fixes": 1, "docs": 1}' in src

    def test_branch_status_ahead_behind_asserted(self, src: str) -> None:
        assert 'branch_status["ahead"] == "1"' in src
        assert 'branch_status["behind"] == "0"' in src

    def test_branch_inventory_asserted(self, src: str) -> None:
        assert 'branch_info["total_local_branches"] == 2' in src
        assert '{"demo/change", "main"}' in src


class TestConfigurationAsserts:
    @pytest.fixture(scope="class")
    def src(self) -> str:
        return _code("foundations/01_configuration.ipynb")

    def test_overlay_diff_asserted(self, src: str) -> None:
        assert "'organization': 'ElectInfo'" in src
        assert "'default_dpi': 200" in src
        assert "assert diff ==" in src

    def test_env_override_roundtrip_asserted(self, src: str) -> None:
        assert "Path(overridden_cache) == Path.cwd() / 'tmp_electinfo_cache'" in src
        assert "'SIEGE_UTILITIES_CACHE_DIR' not in os.environ" in src
        assert "Path(restored_cache) != Path(overridden_cache)" in src

    def test_pydantic_valid_and_invalid_asserted(self, src: str) -> None:
        assert "good.chart_dpi == 300" in src
        assert "good.default_format.value == 'pdf'" in src
        assert 'assert raised' in src
        assert "loc == 'chart_dpi'" in src


class TestCredentialManagementAsserts:
    @pytest.fixture(scope="class")
    def src(self) -> str:
        return _code("config/credential_management.ipynb")

    def test_offline_backends_asserted(self, src: str) -> None:
        assert 'manager.backend_priority == ["files", "env"]' in src
        assert 'manager.available_backends.get("files") is True' in src

    def test_missing_credential_raises_su1_asserted(self, src: str) -> None:
        # The SU-1 claim: a missing credential must raise, not return a value.
        assert "result is sentinel" in src

    def test_env_pattern_and_cleanup_asserted(self, src: str) -> None:
        assert 'db_host == "localhost"' in src
        assert 'os.environ.get("SIEGE_TEST_DB_HOST", "not-set") == "not-set"' in src
