"""#1763: the config/core writers now refuse unsafe new component names.

Each of the seven creators the #1716/#1737 review named as still creating
caller-supplied names outside ``files/`` is routed through
``reject_unsafe_new_directory_names`` / ``reject_unsafe_new_file_path``. These
checks prove each one raises ``PathSecurityError`` on a new component with a
C0/DEL/C1 control character and creates nothing. The structural guarantee that
the reject call is present in each enclosing function is covered by
``tests/guard/test_new_file_creators_guard.py``; this is the behavioural half.
"""

import pytest

from siege_utilities.files.validation import PathSecurityError

ESC = "\x1b"  # a C0 control character


def _unsafe_dir(tmp_path):
    return tmp_path / f"bad{ESC}dir"


def _unsafe_file(tmp_path):
    return tmp_path / f"bad{ESC}name.json"


def test_config_paths_ensure_directory_exists_refuses(tmp_path):
    from siege_utilities.config import paths
    target = _unsafe_dir(tmp_path)
    with pytest.raises(PathSecurityError):
        paths.ensure_directory_exists(target)
    assert not target.exists()


def test_create_directory_structure_refuses_unsafe_key(tmp_path):
    from siege_utilities.config.directories import create_directory_structure
    base = tmp_path / "base"
    with pytest.raises(PathSecurityError):
        create_directory_structure(str(base), {f"child{ESC}": {}})
    assert not (base / f"child{ESC}").exists()


def test_save_client_profile_refuses_unsafe_config_directory(tmp_path):
    from siege_utilities.config.clients import save_client_profile
    target = _unsafe_dir(tmp_path)
    with pytest.raises(PathSecurityError):
        save_client_profile({}, config_directory=str(target))
    assert not target.exists()


def test_google_account_registry_save_refuses(tmp_path):
    from siege_utilities.config.google_account_registry import GoogleAccountRegistry
    target = _unsafe_file(tmp_path)
    with pytest.raises(PathSecurityError):
        GoogleAccountRegistry().save(target)
    assert not target.exists()


def test_save_google_account_profile_refuses_unsafe_config_directory(tmp_path):
    from siege_utilities.config.google_account_registry import save_google_account_profile
    target = _unsafe_dir(tmp_path)
    with pytest.raises(PathSecurityError):
        save_google_account_profile(None, "owner", config_directory=str(target))
    assert not target.exists()


def test_data_source_registry_save_to_yaml_refuses(tmp_path):
    from siege_utilities.config.data_source_registry import DataSourceRegistry
    target = _unsafe_file(tmp_path)
    with pytest.raises(PathSecurityError):
        DataSourceRegistry().save_to_yaml(target)
    assert not target.exists()


def test_configure_shared_logging_refuses_unsafe_log_path(tmp_path):
    from siege_utilities.core.logging import configure_shared_logging
    target = _unsafe_file(tmp_path).with_suffix(".log")
    with pytest.raises(PathSecurityError):
        configure_shared_logging(log_file_path=str(target))
    assert not target.exists()
