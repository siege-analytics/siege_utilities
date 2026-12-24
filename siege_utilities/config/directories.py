"""
Simple directory management for siege_utilities.
Handles directory creation, organization, and path management.
"""

import json
import pathlib
import logging
from typing import Dict, Any, Optional, List

from siege_utilities.files.operations import atomic_write_path

__all__ = [
    'clean_empty_directories',
    'create_directory_structure',
    'create_standard_project_structure',
    'ensure_directories_exist',
    'get_directory_info',
    'list_directory_configs',
    'load_directory_config',
    'save_directory_config',
]

logger = logging.getLogger(__name__)

# Import logging functions from core logging module
try:
    from siege_utilities.core.logging import log_info, log_warning, log_error, log_debug
except ImportError:
    # Fallback if core logging not available yet
    def log_info(message): logger.info(message)
    def log_warning(message): logger.warning(message)
    def log_error(message): logger.error(message)
    def log_debug(message): logger.debug(message)


def create_directory_structure(base_path: str, structure: Dict[str, Any]) -> Dict[str, str]:
    """
    Create a directory structure from a configuration dictionary.

    SECURITY: Validates base path to prevent path traversal attacks.

    Args:
        base_path: Base directory path
        structure: Dictionary defining directory structure

    Returns:
        Dictionary mapping directory names to created paths

    Raises:
        PathSecurityError: If base_path fails security validation

    Example:
        >>> import siege_utilities  # doctest: +SKIP
        >>> structure = {  # doctest: +SKIP
        ...     "data": {"raw": {}, "processed": {}, "output": {}},
        ...     "reports": {},
        ...     "logs": {}
        ... }
        >>> paths = siege_utilities.create_directory_structure("my_project", structure)  # doctest: +SKIP
        >>> print(paths["data/raw"])  # doctest: +SKIP
        >>> create_directory_structure("../../../etc", structure)  # doctest: +SKIP

    Security Changes:
        - Now validates base_path to block path traversal
        - Blocks creating directories in sensitive system locations
    """
    try:
        # Validate base path
        try:
            from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
            base_path_obj = validate_directory_path(base_path, must_exist=False)
        except ImportError:
            base_path_obj = pathlib.Path(base_path)
    except (OSError, ValueError, FileNotFoundError) as e:
        log_error(f"Failed to validate base path: {e}")
        raise

    created_paths = {}

    def create_recursive(current_path: pathlib.Path, struct: Dict[str, Any], prefix: str = ""):
        for name, subdirs in struct.items():
            dir_path = current_path / name
            from siege_utilities.files.validation import reject_unsafe_new_directory_names
            # The base path is validated above, but the structure keys are
            # caller-supplied and were not checked before (#1763).
            reject_unsafe_new_directory_names(dir_path)
            dir_path.mkdir(parents=True, exist_ok=True)

            # Create .gitkeep file
            gitkeep = dir_path / ".gitkeep"
            gitkeep.touch(exist_ok=True)

            # Store the path with a readable key
            key = f"{prefix}/{name}" if prefix else name
            created_paths[key] = str(dir_path)

            log_debug(f"Created directory: {dir_path}")

            # Recursively create subdirectories
            if isinstance(subdirs, dict) and subdirs:
                create_recursive(dir_path, subdirs, key)

    create_recursive(base_path_obj, structure)

    log_info(f"Created directory structure at {base_path_obj} with {len(created_paths)} directories")
    return created_paths


def create_standard_project_structure(project_path: str) -> Dict[str, str]:
    """
    Create a standard project directory structure.

    Args:
        project_path: Path for the project

    Returns:
        Dictionary mapping directory names to paths

    Example:
        >>> import siege_utilities  # doctest: +SKIP
        >>> paths = siege_utilities.create_standard_project_structure("my_analytics_project")  # doctest: +SKIP
        >>> print(f"Data directory: {paths['data']}")  # doctest: +SKIP
    """

    standard_structure = {
        "data": {
            "raw": {},
            "processed": {},
            "external": {}
        },
        "notebooks": {},
        "src": {},
        "reports": {
            "figures": {},
            "tables": {}
        },
        "config": {},
        "logs": {},
        "output": {},
        "docs": {}
    }

    paths = create_directory_structure(project_path, standard_structure)

    # Create some additional files
    project_path_obj = pathlib.Path(project_path)

    # Create README.md
    readme = project_path_obj / "README.md"
    if not readme.exists():
        readme.write_text(f"# {project_path_obj.name}\n\nProject directory created by siege_utilities.\n")

    # Create .gitignore
    gitignore = project_path_obj / ".gitignore"
    if not gitignore.exists():
        gitignore_content = """
# Python
__pycache__/
*.py[cod]
*.so
.env

# Data files
data/raw/*
!data/raw/.gitkeep
logs/*
!logs/.gitkeep

# Jupyter Notebook
.ipynb_checkpoints

# IDE
.vscode/
.idea/

# OS
.DS_Store
Thumbs.db
"""
        gitignore.write_text(gitignore_content.strip())

    log_info(f"Created standard project structure: {project_path}")
    return paths


def save_directory_config(paths: Dict[str, str], config_name: str,
                          config_directory: str = "config") -> str:
    """
    Save directory configuration to JSON file.

    SECURITY: Validates config_directory to prevent path traversal attacks.

    Args:
        paths: Dictionary of directory paths
        config_name: Name for the configuration
        config_directory: Directory to save config files

    Returns:
        Path to saved config file

    Raises:
        PathSecurityError: If config_directory fails security validation

    Example:
        >>> paths = create_standard_project_structure("my_project")  # doctest: +SKIP
        >>> config_file = siege_utilities.save_directory_config(paths, "my_project_dirs")  # doctest: +SKIP
        >>> save_directory_config(paths, "test", "../../etc")  # doctest: +SKIP

    Security Changes:
        - Now validates config_directory to block path traversal
        - Blocks saving configs to sensitive system locations
    """
    # Validate config directory path
    try:
        from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
        config_dir = validate_directory_path(config_directory, must_exist=False)
    except ImportError:
        config_dir = pathlib.Path(config_directory)
    config_dir.mkdir(parents=True, exist_ok=True)

    config_file = config_dir / f"directories_{config_name}.json"

    config = {
        'name': config_name,
        'paths': paths,
        'created_date': str(pathlib.Path().stat().st_mtime)
    }

    with atomic_write_path(config_file) as tmp:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2)

    log_info(f"Saved directory config to: {config_file}")
    return str(config_file)


def load_directory_config(config_name: str, config_directory: str = "config") -> Optional[Dict[str, Any]]:
    """
    Load directory configuration from JSON file.

    SECURITY: Validates config_directory to prevent path traversal attacks.

    Args:
        config_name: Name of the configuration to load
        config_directory: Directory containing config files

    Returns:
        Directory configuration dictionary or None if not found

    Raises:
        PathSecurityError: If config_directory fails security validation

    Example:
        >>> dir_config = siege_utilities.load_directory_config("my_project_dirs")  # doctest: +SKIP
        >>> if dir_config:  # doctest: +SKIP
        ...     print(dir_config['paths']['data'])
        >>> load_directory_config("test", "../../etc")  # doctest: +SKIP

    Security Changes:
        - Now validates config_directory to block path traversal
        - Blocks loading configs from sensitive system locations
    """
    # Validate config directory path
    try:
        from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
        config_dir = validate_safe_path(config_directory, allow_absolute=True)
    except ImportError:
        config_dir = pathlib.Path(config_directory)

    config_file = config_dir / f"directories_{config_name}.json"

    if not config_file.exists():
        log_warning(f"Directory config not found: {config_file}")
        return None

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            config = json.load(f)

        log_info(f"Loaded directory config: {config_name}")
        return config

    except (OSError, json.JSONDecodeError) as e:
        log_error(f"Error loading directory config {config_file}: {e}")
        return None


def ensure_directories_exist(paths: Dict[str, str]) -> bool:
    """
    Ensure all directories in a path configuration exist.

    SECURITY: Validates each directory path to prevent path traversal attacks.

    Args:
        paths: Dictionary of directory paths

    Returns:
        True if all directories exist or were created successfully

    Raises:
        PathSecurityError: If any path fails security validation

    Example:
        >>> dir_config = load_directory_config("my_project_dirs")  # doctest: +SKIP
        >>> if dir_config:  # doctest: +SKIP
        ...     success = siege_utilities.ensure_directories_exist(dir_config['paths'])
        >>> ensure_directories_exist({"bad": "../../etc"})  # doctest: +SKIP

    Security Changes:
        - Now validates each directory path to block path traversal
        - Blocks creating directories in sensitive system locations
    """

    try:
        for name, path in paths.items():
            # Validate each directory path
            try:
                from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
                dir_path = validate_directory_path(path, must_exist=False)
            except ImportError:
                dir_path = pathlib.Path(path)
            dir_path.mkdir(parents=True, exist_ok=True)

            # Ensure .gitkeep exists
            gitkeep = dir_path / ".gitkeep"
            gitkeep.touch(exist_ok=True)

            log_debug(f"Ensured directory exists: {path}")

        log_info(f"Verified/created {len(paths)} directories")
        return True

    except OSError as e:
        log_error(f"Error ensuring directories exist: {e}")
        return False


def get_directory_info(directory_path: str) -> Dict[str, Any]:
    """
    Get information about a directory (size, file count, etc.).

    SECURITY: Validates directory_path to prevent path traversal attacks.

    Args:
        directory_path: Path to directory

    Returns:
        Dictionary with directory information

    Raises:
        PathSecurityError: If directory_path fails security validation

    Example:
        >>> info = siege_utilities.get_directory_info("my_project/data")  # doctest: +SKIP
        >>> print(f"Total files: {info['file_count']}")  # doctest: +SKIP
        >>> get_directory_info("../../etc/passwd")  # doctest: +SKIP

    Security Changes:
        - Now validates directory_path to block path traversal
        - Blocks accessing sensitive system directories
    """
    # Validate directory path
    try:
        from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
        dir_path = validate_safe_path(directory_path, allow_absolute=True)
    except ImportError:
        dir_path = pathlib.Path(directory_path)

    if not dir_path.exists() or not dir_path.is_dir():
        log_warning(f"Directory does not exist: {directory_path}")
        return {}

    try:
        files = list(dir_path.rglob("*"))
        file_count = len([f for f in files if f.is_file()])
        dir_count = len([f for f in files if f.is_dir()])

        total_size = sum(f.stat().st_size for f in files if f.is_file())

        total_size_mb = round(total_size / (1024 * 1024), 2)

        info = {
            'path': str(dir_path),
            'exists': True,
            'file_count': file_count,
            'directory_count': dir_count,
            'total_size_bytes': total_size,
            'total_size_mb': total_size_mb,
            'subdirectories': [str(d.relative_to(dir_path)) for d in dir_path.iterdir() if d.is_dir()]
        }

        log_info(f"Directory info for {directory_path}: {file_count} files, {total_size_mb} MB")
        return info

    except OSError as e:
        log_error(f"Error getting directory info for {directory_path}: {e}")
        return {'path': str(dir_path), 'exists': False, 'error': str(e)}


def clean_empty_directories(base_path: str, keep_gitkeep: bool = True) -> int:
    """
    Remove empty directories (optionally keeping ones with .gitkeep).

    SECURITY: Validates base_path to prevent path traversal attacks.

    Args:
        base_path: Base path to start cleaning from
        keep_gitkeep: If True, don't remove directories that only contain .gitkeep

    Returns:
        Number of directories removed

    Raises:
        PathSecurityError: If base_path fails security validation

    Example:
        >>> removed = siege_utilities.clean_empty_directories("my_project/data")  # doctest: +SKIP
        >>> print(f"Removed {removed} empty directories")  # doctest: +SKIP
        >>> clean_empty_directories("../../etc")  # doctest: +SKIP

    Security Changes:
        - Now validates base_path to block path traversal
        - Blocks cleaning sensitive system directories
    """
    # Validate base path
    try:
        from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
        base_path_obj = validate_directory_path(base_path, must_exist=False)
    except ImportError:
        base_path_obj = pathlib.Path(base_path)

    base_path = base_path_obj

    if not base_path.exists():
        log_warning(f"Base path does not exist: {base_path}")
        return 0

    removed_count = 0

    try:
        # Get all directories, sorted by depth (deepest first)
        directories = [d for d in base_path.rglob("*") if d.is_dir()]
        directories.sort(key=lambda x: len(x.parts), reverse=True)

        for directory in directories:
            try:
                contents = list(directory.iterdir())

                if not contents:
                    # Completely empty
                    directory.rmdir()
                    removed_count += 1
                    log_debug(f"Removed empty directory: {directory}")

                elif keep_gitkeep and len(contents) == 1 and contents[0].name == ".gitkeep":
                    # Only contains .gitkeep, keep it
                    log_debug(f"Keeping directory with .gitkeep: {directory}")

                elif not keep_gitkeep and all(f.name == ".gitkeep" for f in contents):
                    # Remove .gitkeep files and directory
                    for f in contents:
                        f.unlink()
                    directory.rmdir()
                    removed_count += 1
                    log_debug(f"Removed directory with only .gitkeep: {directory}")

            except OSError:
                # Directory not empty or permission error
                continue

        log_info(f"Cleaned {removed_count} empty directories from {base_path}")
        return removed_count

    except OSError as e:
        log_error(f"Error cleaning directories: {e}")
        raise


def list_directory_configs(config_directory: str = "config") -> List[Dict[str, Any]]:
    """
    List all available directory configurations.

    SECURITY: Validates config_directory to prevent path traversal attacks.

    Args:
        config_directory: Directory containing config files

    Returns:
        List of dictionaries with directory config info

    Raises:
        PathSecurityError: If config_directory fails security validation

    Example:
        >>> configs = siege_utilities.list_directory_configs()  # doctest: +SKIP
        >>> for config in configs:  # doctest: +SKIP
        ...     print(f"{config['name']}: {len(config['paths'])} directories")
        >>> list_directory_configs("../../etc")  # doctest: +SKIP

    Security Changes:
        - Now validates config_directory to block path traversal
        - Blocks listing configs from sensitive system locations
    """
    # Validate config directory path
    try:
        from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
        config_dir = validate_safe_path(config_directory, allow_absolute=True)
    except ImportError:
        config_dir = pathlib.Path(config_directory)

    if not config_dir.exists():
        log_info("Config directory does not exist")
        return []

    configs = []

    for config_file in config_dir.glob("directories_*.json"):
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)

            configs.append({
                'name': config['name'],
                'path_count': len(config.get('paths', {})),
                'config_file': str(config_file),
                'paths': list(config.get('paths', {}).keys())
            })

        except (OSError, json.JSONDecodeError, KeyError) as e:
            log_error(f"Error reading directory config {config_file}: {e}")

    log_info(f"Found {len(configs)} directory configurations")
    return configs