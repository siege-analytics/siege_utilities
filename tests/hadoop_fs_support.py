"""Disk-backed Hadoop API doubles; no Spark, JVM or cluster required."""

import posixpath
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

_URI = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]+):(?://([^/]*))?(.*)$")


def _split(value):
    """Split like Hadoop's Path: scheme, authority, path; '#' and '?' stay in the path."""
    match = _URI.match(value)
    if not match:
        return "", "", value
    return match.group(1), match.group(2) or "", match.group(3)


class HadoopPath:
    def __init__(self, value, child=None):
        if child is not None:
            value = value.toString().rstrip("/") + "/" + child
        self.value = str(value)

    def toString(self):
        return self.value

    def toUri(self):
        return SimpleNamespace(getPath=lambda: _split(self.value)[2])

    def getName(self):
        return posixpath.basename(_split(self.value)[2])

    def getParent(self):
        scheme, authority, path = _split(self.value)
        if path == "/":
            return None
        parent = posixpath.dirname(path)
        return HadoopPath(f"{scheme}://{authority}{parent}")

    def equals(self, other):
        return self.value == other.value

    def getFileSystem(self, conf):
        scheme, authority, _ = _split(self.value)
        key = f"{scheme}://{authority}" if scheme else conf.default_fs
        return conf.filesystems[key]


class PathIsNotEmptyDirectoryException(OSError):
    """Stand-in for Hadoop's exception for deleting a non-empty directory."""


class HadoopFileSystem:
    def __init__(self, uri, root=None, non_empty_delete="raise",
                 working_dir="/user/test", rename_between_directories="rename"):
        self.uri = uri
        self.root = root
        self.renames = []
        # Non-recursive delete of a non-empty directory: several Hadoop
        # filesystems raise PathIsNotEmptyDirectoryException, others return
        # False. "raise" or "false" picks which one this double models.
        self.non_empty_delete = non_empty_delete
        # Relative paths are qualified against this directory (the JVM's
        # working directory for the local filesystem).
        self.working_dir = working_dir
        # "copy" models Hadoop's local rename falling back to a file-by-file
        # copy when rename(2) fails, as it does across mounts. Here it applies
        # to any rename between two different parent directories.
        self.rename_between_directories = rename_between_directories
        # While copying, the listing of `watch` is recorded after every file,
        # which is what a concurrent reader of that directory could see.
        self.watch = None
        self.observations = []

    def getUri(self):
        return SimpleNamespace(toString=lambda: self.uri)

    def makeQualified(self, path):
        name = posixpath.normpath(posixpath.join(self.working_dir, _split(path.toString())[2]))
        return HadoopPath(f"{self.uri}{name}")

    def getWorkingDirectory(self):
        # Hadoop qualifies relative paths against this directory, not Python's cwd.
        return HadoopPath(f"{self.uri}{self.working_dir}")

    def local(self, path):
        if isinstance(path, str):
            path = HadoopPath(path)
        name = _split(self.makeQualified(path).toString())[2]
        return self.root / name.lstrip("/") if self.root else Path(name)

    def _observe(self):
        if self.watch is not None:
            watched = Path(self.watch)
            self.observations.append(
                sorted(p.relative_to(watched).as_posix() for p in watched.rglob("*") if p.is_file())
                if watched.is_dir() else None
            )

    def exists(self, path):
        return self.local(path).exists()

    def isDirectory(self, path):
        return self.local(path).is_dir()

    def mkdirs(self, path):
        self.local(path).mkdir(parents=True, exist_ok=True)
        return True

    def delete(self, path, recursive):
        local = self.local(path)
        if not local.exists():
            return False
        if local.is_dir():
            if not recursive and any(local.iterdir()):
                if self.non_empty_delete == "false":
                    return False
                raise PathIsNotEmptyDirectoryException(
                    f"`{path.toString()}': Directory is not empty"
                )
            shutil.rmtree(local) if recursive else local.rmdir()
        else:
            local.unlink()
        return True

    def rename(self, source, destination):
        self.renames.append((source.toString(), destination.toString()))
        src, dst = self.local(source), self.local(destination)
        if not src.exists() or not dst.parent.is_dir():
            return False
        # Hadoop nests the source inside an existing destination directory.
        if dst.is_dir():
            dst /= src.name
        if self.rename_between_directories == "copy" and src.parent != dst.parent:
            # FileUtil.copy(..., deleteSource=true): file by file, then delete.
            dst.mkdir()
            self._observe()
            for entry in sorted(src.rglob("*")):
                target = dst / entry.relative_to(src)
                if entry.is_dir():
                    target.mkdir(exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(entry, target)
                    self._observe()
            shutil.rmtree(src)
            return True
        src.rename(dst)
        self._observe()
        return True

    def listFiles(self, path, recursive):
        base = self.local(path)
        entries = sorted(base.rglob("*") if recursive else base.iterdir())
        statuses = []
        for entry in entries:
            if entry.is_file():
                child = HadoopPath(path, entry.relative_to(base).as_posix())
                statuses.append(SimpleNamespace(
                    getPath=lambda child=child: child,
                    getLen=lambda size=entry.stat().st_size: size,
                ))
        iterator = iter(statuses)
        remaining = len(statuses)

        def next_status():
            nonlocal remaining
            remaining -= 1
            return next(iterator)

        return SimpleNamespace(hasNext=lambda: remaining > 0, next=next_status)


def spark_session(*filesystems):
    """Build only the Spark attributes used to resolve Hadoop paths."""
    conf = SimpleNamespace(
        default_fs=filesystems[0].uri,
        filesystems={fs.uri: fs for fs in filesystems},
    )
    return SimpleNamespace(
        _jsc=SimpleNamespace(hadoopConfiguration=lambda: conf),
        _jsparkSession=SimpleNamespace(
            sessionState=lambda: SimpleNamespace(newHadoopConf=lambda: conf)),
        _jvm=SimpleNamespace(org=SimpleNamespace(apache=SimpleNamespace(
            hadoop=SimpleNamespace(fs=SimpleNamespace(Path=HadoopPath)),
        ))),
    )


class HadoopWriter:
    def __init__(self, fs, files=None):
        self.fs = fs
        self.files = files if files is not None else {
            "part-00000.csv": "id,name\n1,Ada\n", "_SUCCESS": "",
        }
        self.calls = []

    def mode(self, value):
        self.calls.append(("mode", value))
        return self

    def format(self, value):
        self.calls.append(("format", value))
        return self

    def option(self, key, value):
        self.calls.append(("option", key, value))
        return self

    def save(self, destination):
        self.calls.append(("save", destination))
        base = self.fs.local(destination)
        base.mkdir(parents=True, exist_ok=True)
        for name, content in self.files.items():
            target = base / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)


def dataframe(fs, writer=None, *other_filesystems):
    return SimpleNamespace(
        write=writer if writer is not None else HadoopWriter(fs),
        sparkSession=spark_session(fs, *other_filesystems),
    )
