"""
Modern path utilities for siege_utilities.
Provides clean, type-safe path manipulation utilities.
"""

import os
import zipfile
import logging
from pathlib import Path
from typing import Union, Optional, BinaryIO

# Get logger for this module
log = logging.getLogger(__name__)

# Type aliases
FilePath = Union[str, Path]

def ensure_path_exists(desired_path: FilePath) -> Path:
    """
    Ensure a directory path exists, creating it if necessary.

    SECURITY: Validates paths to prevent path traversal and sensitive file access.

    Args:
        desired_path: Path to ensure exists

    Returns:
        Path object for the created directory

    Raises:
        PathSecurityError: If path fails security validation

    Example:
        >>> path = ensure_path_exists("logs/2024/01")  # doctest: +SKIP
        >>> print(f"Directory created: {path}")  # doctest: +SKIP
        >>> ensure_path_exists("../../../etc")  # doctest: +SKIP
    """
    try:
        # Validate path
        try:
            from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
            path_obj = validate_directory_path(desired_path, must_exist=False)
        except ImportError:
            path_obj = Path(desired_path)

        path_obj.mkdir(parents=True, exist_ok=True)

        # Create .gitkeep file to ensure directory is tracked by git
        gitkeep_file = path_obj / '.gitkeep'
        if not gitkeep_file.exists():
            gitkeep_file.touch()
            log.debug(f"Created .gitkeep file in {path_obj}")

        log.info(f"Ensured path exists: {path_obj}")
        return path_obj

    except OSError as e:
        log.error(f"Failed to create path {desired_path}: {e}")
        raise

def _zip_member_write_path(target_dir: Path, member: str) -> Path:
    """Return where ``ZipFile.extract(member, target_dir)`` writes ``member``.

    Mirrors ``zipfile.ZipFile._extract_member``: separators are normalised,
    a drive is stripped, and empty, ``.`` and ``..`` parts are dropped, so the
    unsafe-name check sees the name that is actually created (#1737).
    """
    arcname = member.replace("/", os.path.sep)
    if os.path.altsep:
        arcname = arcname.replace(os.path.altsep, os.path.sep)
    arcname = os.path.splitdrive(arcname)[1]
    parts = [p for p in arcname.split(os.path.sep) if p not in ("", os.path.curdir, os.path.pardir)]
    return target_dir.joinpath(*parts)

# ── Bounded, streaming archive extraction (#1583) ─────────────────────────
# A small compressed archive can declare (or actually hold) a huge uncompressed
# payload — a "zip bomb" — so extracting or reading a member whole can fill the
# disk or exhaust RAM. Callers that handle third-party archives (RDH, NCES,
# QCEW) extract through the helpers below, which bound the total uncompressed
# size and member count and stream members in bounded chunks instead of
# materialising them. CPython's ZipFile.extract already strips absolute/".."
# member paths on write; these helpers add the missing size/count bound.
_MAX_UNCOMPRESSED_BYTES = 4 * 1024 ** 3   # 4 GiB total, per archive
_MAX_ARCHIVE_MEMBERS = 50_000
_STREAM_CHUNK_BYTES = 1024 * 1024         # 1 MiB


def _bounded_copy(src: BinaryIO, dst: BinaryIO, limit: int) -> int:
    """Stream ``src`` into ``dst`` in chunks, raising ``ValueError`` if more
    than ``limit`` bytes are read. Returns the number of bytes copied.

    The Zip header's declared size can lie, so the real decompressed stream is
    capped here, not just the declared ``file_size`` (#1583).
    """
    copied = 0
    while True:
        chunk = src.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            return copied
        copied += len(chunk)
        if copied > limit:
            raise ValueError(
                f"archive member exceeds the {limit} byte uncompressed limit"
            )
        dst.write(chunk)


def _check_zip_bounds(zip_ref: zipfile.ZipFile, *, max_total_bytes: int,
                      max_members: int) -> list:
    """Reject an archive whose declared member count or total uncompressed size
    exceeds the given bounds, before any member is extracted (#1583)."""
    infos = zip_ref.infolist()
    if len(infos) > max_members:
        raise ValueError(
            f"archive has {len(infos)} members, exceeding the "
            f"{max_members} member limit"
        )
    total = 0
    for info in infos:
        total += info.file_size
        if total > max_total_bytes:
            raise ValueError(
                f"archive declares {total} uncompressed bytes, exceeding the "
                f"{max_total_bytes} byte limit"
            )
    return infos


def _safe_extractall(zip_ref: zipfile.ZipFile, dest: FilePath, *,
                     max_total_bytes: int = _MAX_UNCOMPRESSED_BYTES,
                     max_members: int = _MAX_ARCHIVE_MEMBERS) -> Path:
    """Extract every member of ``zip_ref`` into ``dest``, bounding the total
    uncompressed size and member count first and streaming each member to disk.

    A drop-in replacement for ``zip_ref.extractall(dest)`` that cannot fill the
    disk from a zip bomb (#1583): each member is streamed in bounded chunks.
    Member paths are normalised through
    :func:`_zip_member_write_path` (absolute and ``..`` components dropped, as
    CPython does), so nothing is written outside ``dest``.
    """
    dest = Path(dest)
    infos = _check_zip_bounds(
        zip_ref, max_total_bytes=max_total_bytes, max_members=max_members
    )
    remaining = max_total_bytes
    for info in infos:
        target = _zip_member_write_path(dest, info.filename)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zip_ref.open(info) as src, open(target, "wb") as dst:
            remaining -= _bounded_copy(src, dst, remaining)
    return dest


def _stream_zip_member(zip_ref: zipfile.ZipFile, member, dst: BinaryIO, *,
                       max_bytes: int = _MAX_UNCOMPRESSED_BYTES) -> int:
    """Stream a single zip ``member`` into the open binary file ``dst`` without
    reading it whole into memory, enforcing a maximum uncompressed size (#1583).

    ``member`` may be a member name or a ``ZipInfo``. Returns bytes written.
    """
    info = zip_ref.getinfo(member) if isinstance(member, str) else member
    if info.file_size > max_bytes:
        raise ValueError(
            f"zip member {info.filename!r} declares {info.file_size} bytes, "
            f"exceeding the {max_bytes} byte limit"
        )
    with zip_ref.open(info) as src:
        return _bounded_copy(src, dst, max_bytes)


def unzip_file_to_directory(zip_file_path: FilePath,
                           extract_to: Optional[FilePath] = None,
                           create_subdirectory: bool = True) -> Path:
    """
    Extract a zip file to a directory.

    SECURITY: Validates paths to prevent zip slip attacks and path traversal.

    Args:
        zip_file_path: Path to the zip file
        extract_to: Directory to extract to (defaults to zip file's parent)
        create_subdirectory: Whether to create a subdirectory for extracted files

    Returns:
        Path to the extraction directory

    Raises:
        FileNotFoundError: If zip file does not exist or is not a file
        zipfile.BadZipFile: If file is not a valid zip
        PathSecurityError: If paths fail security validation
        OSError: If extraction fails

    Example:
        >>> extract_dir = unzip_file_to_directory("data.zip")  # doctest: +SKIP
        >>> print(f"Files extracted to: {extract_dir}")  # doctest: +SKIP
    """
    try:
        from siege_utilities.files.validation import validate_file_path, validate_directory_path, PathSecurityError  # noqa: F401, F811
        zip_path = validate_file_path(zip_file_path, must_exist=True)
    except ImportError:
        zip_path = Path(zip_file_path)

    if not zip_path.exists():
        raise FileNotFoundError(f"Zip file does not exist: {zip_path}")

    if not zip_path.is_file():
        raise FileNotFoundError(f"Path is not a file: {zip_path}")

    if extract_to is None:
        extract_to = zip_path.parent

    try:
        from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
        extract_dir = validate_directory_path(extract_to, must_exist=False)
    except ImportError:
        extract_dir = Path(extract_to)

    if create_subdirectory:
        subdir_name = zip_path.stem
        target_dir = extract_dir / subdir_name
        try:
            # The subdirectory is named after the zip, so it is validated too (#1692).
            from siege_utilities.files.validation import validate_directory_path  # noqa: F811
            target_dir = validate_directory_path(target_dir, must_exist=False)
        except ImportError:
            pass
    else:
        target_dir = extract_dir

    with zipfile.ZipFile(zip_path, 'r') as zip_ref:
        target_resolved = target_dir.resolve()
        members = []
        for member in zip_ref.namelist():
            try:
                (target_dir / member).resolve().relative_to(target_resolved)
            except ValueError:
                log.warning(
                    "Zip slip attempt detected, skipping member: %r", member,
                )
                continue
            members.append(member)
        # Refuse the whole archive, before creating anything, if extraction
        # would create a directory or file with an unsafe name (#1716, #1737).
        # Check the path zipfile actually writes: it drops '', '.' and '..'
        # parts, so 'a/../f<ESC>.txt' lands at 'a/f<ESC>.txt'.
        from siege_utilities.files.validation import reject_unsafe_new_file_path
        for member in members:
            reject_unsafe_new_file_path(target_dir / member)
            reject_unsafe_new_file_path(_zip_member_write_path(target_dir, member))
        target_dir.mkdir(parents=True, exist_ok=True)
        for member in members:
            zip_ref.extract(member, target_dir)

    log.info(f"Extracted {zip_path} to {target_dir}")
    return target_dir

def get_file_extension(file_path: FilePath) -> str:
    """
    Get the file extension from a file path.

    SECURITY: Validates paths to prevent path traversal attacks.

    Args:
        file_path: Path to the file

    Returns:
        File extension (including the dot)

    Raises:
        PathSecurityError: If path fails security validation

    Example:
        >>> ext = get_file_extension("document.pdf")  # doctest: +SKIP
        >>> print(f"File extension: {ext}")  # doctest: +SKIP
        >>> get_file_extension("../../../etc/passwd")  # doctest: +SKIP
    """
    try:
        # Validate path
        try:
            from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
            path_obj = validate_safe_path(file_path, allow_absolute=True)
        except ImportError:
            path_obj = Path(file_path)

        return path_obj.suffix
    except PathSecurityError:
        raise
    except (OSError, TypeError) as e:
        log.error(f"Failed to get extension for {file_path}: {e}")
        raise

def get_file_name_without_extension(file_path: FilePath) -> str:
    """
    Get the file name without its extension.

    SECURITY: Validates paths to prevent path traversal attacks.

    Args:
        file_path: Path to the file

    Returns:
        File name without extension

    Raises:
        PathSecurityError: If path fails security validation

    Example:
        >>> name = get_file_name_without_extension("document.pdf")  # doctest: +SKIP
        >>> print(f"File name: {name}")  # doctest: +SKIP
        >>> get_file_name_without_extension("../../../etc/shadow")  # doctest: +SKIP
    """
    try:
        # Validate path
        try:
            from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
            path_obj = validate_safe_path(file_path, allow_absolute=True)
        except ImportError:
            path_obj = Path(file_path)

        return path_obj.stem
    except PathSecurityError:
        raise
    except (OSError, TypeError) as e:
        log.error(f"Failed to get filename for {file_path}: {e}")
        raise

def is_hidden_file(file_path: FilePath) -> bool:
    """
    Check if a file or directory is hidden.

    SECURITY: Validates paths to prevent path traversal attacks.

    Args:
        file_path: Path to check

    Returns:
        True if the file/directory is hidden

    Raises:
        PathSecurityError: If path fails security validation

    Example:
        >>> if is_hidden_file(".config"):  # doctest: +SKIP
        ...     print("Hidden file detected")
        >>> is_hidden_file("../../.ssh/id_rsa")  # doctest: +SKIP
    """
    try:
        # Validate path
        try:
            from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
            path_obj = validate_safe_path(file_path, allow_absolute=True)
        except ImportError:
            path_obj = Path(file_path)

        return path_obj.name.startswith('.')
    except PathSecurityError:
        raise
    except (OSError, TypeError) as e:
        log.error(f"Failed to check if hidden: {file_path}: {e}")
        raise

def get_relative_path(base_path: FilePath, target_path: FilePath) -> Path:
    """
    Get the relative path from base_path to target_path.

    SECURITY: Validates both base and target paths to prevent path traversal attacks.

    Args:
        base_path: Base directory path
        target_path: Target file/directory path

    Returns:
        Relative path from base to target

    Raises:
        ValueError: If target is not relative to base
        PathSecurityError: If paths fail security validation

    Example:
        >>> rel_path = get_relative_path("/home/user", "/home/user/documents/file.txt")  # doctest: +SKIP
        >>> print(f"Relative path: {rel_path}")  # doctest: +SKIP
    """
    try:
        from siege_utilities.files.validation import validate_safe_path, PathSecurityError  # noqa: F401, F811
        base = validate_safe_path(base_path, allow_absolute=True)
        target = validate_safe_path(target_path, allow_absolute=True)
    except ImportError:
        base = Path(base_path).resolve()
        target = Path(target_path).resolve()

    try:
        return target.relative_to(base)
    except ValueError as e:
        raise ValueError(f"Target {target} is not relative to base {base}") from e

def find_files_by_pattern(directory: FilePath,
                         pattern: str = "*",
                         recursive: bool = False) -> list[Path]:
    """
    Find files matching a pattern in a directory.

    SECURITY: Validates directory path to prevent path traversal attacks.

    Args:
        directory: Directory to search in
        pattern: Glob pattern to match
        recursive: Whether to search recursively

    Returns:
        List of matching file paths

    Raises:
        PathSecurityError: If path fails security validation
        OSError: If the directory cannot be read

    Example:
        >>> files = find_files_by_pattern("data", "*.csv", recursive=True)  # doctest: +SKIP
        >>> print(f"Found {len(files)} CSV files")  # doctest: +SKIP
        >>> find_files_by_pattern("../../../etc", "*")  # doctest: +SKIP
    """
    try:
        # Validate directory path
        try:
            from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
            dir_path = validate_directory_path(directory, must_exist=True)
        except ImportError:
            dir_path = Path(directory)

        if not dir_path.exists():
            raise FileNotFoundError(f"Directory does not exist: {dir_path}")
        if not dir_path.is_dir():
            raise FileNotFoundError(f"Path is not a directory: {dir_path}")

        if recursive:
            files = list(dir_path.rglob(pattern))
        else:
            files = list(dir_path.glob(pattern))

        # Filter to only files (not directories)
        files = [f for f in files if f.is_file()]

        log.debug(f"Found {len(files)} files matching '{pattern}' in {dir_path}")
        return sorted(files)
    except (PathSecurityError, FileNotFoundError):
        raise
    except OSError as e:
        raise OSError(f"Failed to find files in {directory}: {e}") from e

def create_backup_path(original_path: FilePath,
                      backup_suffix: str = ".backup",
                      backup_dir: Optional[FilePath] = None) -> Path:
    """
    Create a backup path for a file.

    SECURITY: Validates both original and backup paths to prevent path traversal attacks.

    Args:
        original_path: Path to the original file
        backup_suffix: Suffix to add to the backup filename
        backup_dir: Directory to place backup in (defaults to original file's directory)

    Returns:
        Path for the backup file

    Raises:
        PathSecurityError: If paths fail security validation

    Example:
        >>> backup_path = create_backup_path("config.yaml", ".bak")  # doctest: +SKIP
        >>> print(f"Backup will be saved to: {backup_path}")  # doctest: +SKIP
        >>> create_backup_path("/etc/passwd", ".bak")  # doctest: +SKIP
    """
    try:
        # Validate original path
        try:
            from siege_utilities.files.validation import validate_safe_path, validate_directory_path, PathSecurityError  # noqa: F401, F811
            original = validate_safe_path(original_path, allow_absolute=True)
        except ImportError:
            original = Path(original_path)

        if backup_dir is None:
            backup_dir = original.parent

        # Validate backup directory
        try:
            from siege_utilities.files.validation import validate_directory_path, PathSecurityError  # noqa: F401, F811
            backup_dir_path = validate_directory_path(backup_dir, must_exist=False)
        except ImportError:
            backup_dir_path = Path(backup_dir)

        backup_dir_path.mkdir(parents=True, exist_ok=True)

        # Create backup filename
        backup_name = original.stem + backup_suffix + original.suffix
        backup_path = backup_dir_path / backup_name

        log.debug(f"Created backup path: {backup_path}")
        return backup_path
    except PathSecurityError:
        raise
    except OSError as e:
        log.error(f"Failed to create backup path for {original_path}: {e}")
        raise

def normalize_path(path: FilePath) -> Path:
    """
    Normalize a file path, resolving any relative components.

    This function expands ~ (home directory), resolves .. (parent directory),
    and converts to an absolute path. It does NOT validate for security -
    use validate_safe_path() if you need security validation.

    Args:
        path: Path to normalize

    Returns:
        Normalized absolute path

    Example:
        >>> norm_path = normalize_path("~/../data/file.txt")  # doctest: +SKIP
        >>> print(f"Normalized path: {norm_path}")  # doctest: +SKIP
        >>> norm_path = normalize_path("./../data/file.txt")  # doctest: +SKIP
    """
    try:
        path_obj = Path(path).expanduser().resolve()
        log.debug(f"Normalized {path} to {path_obj}")
        return path_obj
    except (OSError, RuntimeError, TypeError) as e:
        log.error(f"Failed to normalize path {path}: {e}")
        raise

# Backward compatibility aliases
unzip_file_to_its_own_directory = unzip_file_to_directory

__all__ = [  # noqa: RUF022 -- '# Backward compatibility' groups compat-shim exports
    'ensure_path_exists',
    'unzip_file_to_directory',
    'get_file_extension',
    'get_file_name_without_extension',
    'is_hidden_file',
    'get_relative_path',
    'find_files_by_pattern',
    'create_backup_path',
    'normalize_path',
    # Backward compatibility
    'unzip_file_to_its_own_directory'
]
