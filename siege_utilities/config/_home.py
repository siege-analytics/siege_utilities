"""Home lookup and private-directory creation shared by lazy config defaults.

An unmapped POSIX uid uses ``<tempdir>/siege_utilities-<uid>`` as its
home substitute. On Windows the substitute is ``<tempdir>/siege_utilities``.

``_fallback_home_directory`` and ``_home_directory`` only resolve paths; they
do not create directories. ``_create_private_directory`` and
``_ensure_fallback_home_directory`` DO create the no-home fallback root, and
create it the one safe way: mode ``0o700``, owned by this uid, not group- or
other-writable, not a symlink, and not under an untrusted temp parent.

This matters because that fallback root is shared: the config manager uses it
as its config directory and refuses it unless it is private, while ~30 cache
and path defaults also point at it. Whoever creates it first must create it the
same way, or the config manager (or a later safety check) rejects what an
earlier ``mkdir`` left behind under the process umask (#2022, following #1659).
"""

import os
from pathlib import Path
import stat
import tempfile

_PRIVATE_DIR_REMEDY = (
    "Set a private HOME or SIEGE_* directory override to a path you own."
)


def _fallback_home_directory() -> Path:
    suffix = f"-{os.getuid()}" if hasattr(os, "getuid") else ""
    return Path(tempfile.gettempdir()) / f"siege_utilities{suffix}"


def _home_directory() -> Path:
    """Return the home directory, or a temporary substitute if unavailable."""
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        return _fallback_home_directory()


def _reject_untrusted_temp_parent(path: Path, description: str, remedy: str) -> None:
    """Fail closed if ``path``'s parent is a non-sticky world/group-writable dir.

    Standard ``/tmp`` is world-writable but sticky (``S_ISVTX``), so another uid
    cannot delete or replace a directory we own inside it. A writable parent
    *without* the sticky bit gives an attacker a window to swap our directory
    entry between validation and use, so we refuse to place a private directory
    there (#1659).
    """
    if os.name != "posix":
        return
    try:
        pmeta = os.lstat(path.parent)
    except OSError as exc:
        raise ValueError(
            f"Cannot stat parent of {description} {path}: {exc}"
        ) from exc
    if (pmeta.st_mode & 0o022) and not (pmeta.st_mode & stat.S_ISVTX):
        raise ValueError(
            f"Refusing {description} {path}: its parent is group/other-writable "
            f"without the sticky bit (untrusted temp). {remedy}"
        )


def _create_private_directory(
    path: Path,
    *,
    description: str = "private directory",
    remedy: str = _PRIVATE_DIR_REMEDY,
) -> Path:
    """Create ``path`` as a private directory (mode ``0o700``) and validate it.

    An existing directory must be owned by this uid, not group- or
    other-writable, a real directory (not a symlink), and not under an
    untrusted temp parent; otherwise ``ValueError`` is raised and nothing is
    read. On POSIX the check and the mode fix act on a single
    ``O_DIRECTORY | O_NOFOLLOW`` file descriptor (``fstat`` + ``fchmod`` on the
    inode), closing the time-of-check/time-of-use window a separate
    ``lstat``/``chmod`` on the pathname would leave on an untrusted temp mount
    (#1659). This is the shared creator for the no-home fallback root so every
    subsystem produces the identical, config-manager-acceptable directory
    (#2022).
    """
    try:
        path.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass

    if os.name == "posix" and hasattr(os, "getuid"):
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError as exc:
            # ELOOP (symlink under O_NOFOLLOW) or ENOTDIR -> fail closed.
            raise ValueError(
                f"Unsafe {description} {path}: not a real directory ({exc}). {remedy}"
            ) from exc
        try:
            metadata = os.fstat(fd)
            if not stat.S_ISDIR(metadata.st_mode):
                raise ValueError(
                    f"Unsafe {description} {path}: not a real directory"
                )
            if metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
                raise ValueError(
                    f"Unsafe {description} {path}: must be owned by uid "
                    f"{os.getuid()} and not group/other-writable. {remedy}"
                )
            _reject_untrusted_temp_parent(path, description, remedy)
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        return path

    # Non-POSIX (no uid/O_NOFOLLOW/fchmod): a per-user AppData/temp path inherits
    # the user's ACL. Validate with a no-follow lstat and fail closed on a
    # symlink or non-directory so a substituted leaf is never read.
    metadata = path.lstat()
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"Unsafe {description} {path}: not a real directory")
    return path


def _ensure_cache_directory(path: Path) -> Path:
    """Create ``path`` (like ``mkdir(parents=True, exist_ok=True)``), but when it
    lives under the no-home fallback root, create that shared root privately
    first.

    Path *resolution* stays pure (callers still build defaults from
    :func:`_home_directory`); the private-root guarantee is applied here, at
    creation time. When a real home is in use ``path`` is not under the temp
    fallback root, so this is a plain ``mkdir``. When the no-home fallback is in
    use the shared root ``<tempdir>/siege_utilities-<uid>`` is created with mode
    ``0o700`` and validated (owner/mode/parent) before the rest of the tree is
    created, so a cache ``mkdir`` running first under the process umask cannot
    leave the root group/other-writable for the config manager to reject, and a
    pre-planted root with the wrong owner or mode is refused (#2022).
    """
    root = _fallback_home_directory()
    try:
        under_fallback_root = path == root or root in path.parents
    except (OSError, ValueError):
        under_fallback_root = False
    if under_fallback_root:
        _create_private_directory(root, description="fallback home directory")
    path.mkdir(parents=True, exist_ok=True)
    return path
