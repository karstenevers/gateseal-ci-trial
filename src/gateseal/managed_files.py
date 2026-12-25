"""Read and write the files that gateseal owns, following no link.

This module, directory_locks and the fetch stop in sources are the only
places that hold code for one operating system. On Linux and macOS each file
is opened through handles of its directories and with no-follow flags, so a
link that replaces a part of the path cannot move a read or a write. Windows
has neither: there a file is named by its whole path, after a check that no
part of the path is a link or a junction. A link made after that check can
still move it.
"""

import contextlib
import os
import shutil
import stat
import sys
import uuid
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path

from gateseal.diagnostics import GatesealError
from gateseal.npm_tool import LOCK as LOCK

MANIFEST = "gateseal.toml"

LOCK_FORMAT = 2
"""The Lock format, which changes only when the ownership ledger changes."""

CONFIG = ".pre-commit-config.yaml"

NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)  # pytestmut: skip -- Windows lacks it
"""Refuse a link at the last part of a path. Windows has no such flag."""

NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)  # pytestmut: skip -- Windows lacks it
"""Open a FIFO without waiting for a writer. Windows has no FIFO."""

BINARY: int = getattr(os, "O_BINARY", 0)
"""Read and write bytes unchanged. Only Windows changes line ends without it."""


def tracked_bytes(data: bytes) -> bytes:
    """Return a tracked file's bytes as Git stores them.

    With core.autocrlf, Git checks these files out with CRLF line endings but
    stores and compares them with LF, so gateseal reads them the same way.
    """
    return data.replace(b"\r\n", b"\n")


def relative_name(name: str) -> str:
    if not name or "\\" in name or ":" in name or "\x00" in name:
        raise GatesealError("unsafe_path", "Expected a contained relative path.")
    if any(part in ("", ".", "..") for part in name.split("/")) or name.startswith("/"):
        raise GatesealError("unsafe_path", f"Unsafe relative path {name!r}.")
    return name


@dataclass(frozen=True)
class Directory:
    """An open ordinary directory: its handle, or None on Windows, and its path."""

    path: Path
    fd: int | None

    def name(self, file: str) -> str:
        """Return how a call names file in this directory, with dir_fd=fd."""
        # pytestmut: off -- only Windows has no handle
        if self.fd is None:
            return str(self.path / file)
        # pytestmut: on
        return file

    def names(self) -> list[str]:
        """Return the name of each entry in this directory."""
        # pytestmut: off -- only Windows has no handle
        if self.fd is None:
            return os.listdir(self.path)
        # pytestmut: on
        return os.listdir(self.fd)


@contextlib.contextmanager
def open_directory(path: Path) -> Generator[Directory]:
    """Open path as an ordinary directory, or raise unsafe_path.

    A missing part raises FileNotFoundError. Any other part that is not an
    ordinary directory, such as a link, is an unsafe_path.
    """
    absolute = path.absolute()
    # pytestmut: off -- only Windows runs it
    if sys.platform == "win32":
        for depth in range(1, len(absolute.parts) + 1):
            part = Path(*absolute.parts[:depth])
            found = os.lstat(part)
            reparse = found.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            if reparse or not stat.S_ISDIR(found.st_mode):
                raise GatesealError(
                    "unsafe_path", f"Cannot open ordinary directory {path}."
                )
        yield Directory(absolute, None)
        return
    # pytestmut: on
    # pytestmut: off[bit.and_or] -- the anchor / is a directory
    fd = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY)
    # pytestmut: on
    try:
        for part in absolute.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
    except FileNotFoundError:
        os.close(fd)
        raise
    except OSError as exc:
        os.close(fd)
        raise GatesealError(
            "unsafe_path", f"Cannot open ordinary directory {path}."
        ) from exc
    try:
        yield Directory(absolute, fd)
    finally:
        os.close(fd)


def _identity(found: os.stat_result) -> tuple[int, ...]:
    """Return what changes when a file is replaced or written.

    On Windows a stat by path leaves out fields that a stat of a handle
    fills, so only the size and the time of the last write compare there.
    """
    # pytestmut: off -- only Windows runs it
    if sys.platform == "win32":
        return (found.st_size, found.st_mtime_ns)
    # pytestmut: on
    return (
        found.st_dev,
        found.st_ino,
        found.st_size,
        found.st_mtime_ns,
        found.st_ctime_ns,
    )


def read(root: Path, name: str, *, non_executable: bool = False) -> bytes:
    """Read a regular file under root without following symlinks.

    O_NONBLOCK lets a FIFO be opened and rejected instead of hanging the open.
    """
    relative_name(name)
    with open_directory(root / Path(name).parent) as directory:
        file = directory.name(Path(name).name)
        try:
            # pytestmut: off -- only Windows runs it
            if sys.platform == "win32":
                found = os.lstat(file)
                if found.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise GatesealError("unsafe_path", f"{name} is a link.")
            # pytestmut: on
            # pytestmut: off[bit.and_or] -- O_BINARY is 0 off Windows
            flags = os.O_RDONLY | NOFOLLOW | NONBLOCK | BINARY
            # pytestmut: on
            source = os.open(file, flags, dir_fd=directory.fd)
            with os.fdopen(source, "rb") as handle:
                before = os.fstat(handle.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise GatesealError("unsafe_path", f"{name} is not a regular file.")
                data = handle.read()
                after = os.fstat(handle.fileno())
                # pytestmut: off[bool.literal] -- only a race swaps in a link
                now = os.stat(file, dir_fd=directory.fd, follow_symlinks=False)
                # pytestmut: on

                # pytestmut: off[bool.and_or] -- only a race changes one stat
                if _identity(before) != _identity(after) or _identity(
                    after
                ) != _identity(now):
                    # pytestmut: on
                    raise GatesealError(
                        "concurrent_change", f"{name} changed during reading."
                    )
                observed = stat.S_IMODE(after.st_mode)
                if non_executable and observed & 0o111:
                    raise GatesealError(
                        "file_mode_mismatch",
                        f"{name} has mode {observed:04o}; "
                        "restore non-executable permissions.",
                    )
                return data
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise GatesealError(
                "unsafe_path", f"Cannot read regular file {name}."
            ) from exc


def read_optional(
    root: Path, name: str, *, non_executable: bool = False
) -> bytes | None:
    try:
        return read(root, name, non_executable=non_executable)
    except FileNotFoundError:
        return None


def make_parents(root: Path, name: str) -> None:
    """Create each missing directory of name under root, following no link.

    Each component is opened as an ordinary directory before the next is made
    in it, so a symlinked ancestor fails as unsafe_path.
    """
    parts = Path(relative_name(name)).parts[:-1]
    for depth, part in enumerate(parts):
        with (
            open_directory(root.joinpath(*parts[:depth])) as directory,
            contextlib.suppress(FileExistsError),
        ):
            os.mkdir(directory.name(part), 0o755, dir_fd=directory.fd)


def remove(root: Path, name: str) -> None:
    """Delete the file name under root, following no link; a missing one is fine."""
    with (
        open_directory(root / Path(relative_name(name)).parent) as parent,
        contextlib.suppress(FileNotFoundError),
    ):
        os.unlink(parent.name(Path(name).name), dir_fd=parent.fd)


def remove_tree(path: str | Path, dir_fd: int | None = None) -> None:
    """Delete the tree at path, as far as the system allows, following no link.

    Windows deletes no read-only file, and each pack that Git writes is one,
    so there a file that stays is deleted as a writable one.
    """

    # pytestmut: off -- only Windows refuses to delete a read-only file
    def delete_as_writable(
        function: Callable[[str], object], name: str, _: object
    ) -> None:
        with contextlib.suppress(OSError):
            deletes = function in (os.unlink, os.rmdir)
            if deletes and dir_fd is None and not os.path.islink(name):
                os.chmod(name, stat.S_IWRITE)
                function(name)

    # pytestmut: on
    shutil.rmtree(path, onerror=delete_as_writable, dir_fd=dir_fd)


def write_atomic(path: Path, content: bytes, mode: int) -> None:
    """Replace path with content in one step, so a stopped write leaves the old file."""
    with open_directory(path.parent) as parent:
        temporary = parent.name(".gateseal-" + uuid.uuid4().hex)
        # pytestmut: off[bit.and_or] -- the uuid4 name is always new, and O_BINARY
        # is 0 off Windows
        exclusive = os.O_EXCL | NOFOLLOW
        flags = os.O_WRONLY | os.O_CREAT | exclusive | BINARY
        # pytestmut: on
        descriptor = os.open(temporary, flags, mode, dir_fd=parent.fd)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                if sys.platform != "win32":
                    os.fchmod(handle.fileno(), mode)
                # pytestmut: off[stmt.call_remove] -- only a power loss tells
                os.fsync(handle.fileno())
                # pytestmut: on
            target = parent.name(path.name)
            os.replace(temporary, target, src_dir_fd=parent.fd, dst_dir_fd=parent.fd)
            # pytestmut: off -- only a power loss tells
            if parent.fd is not None:
                os.fsync(parent.fd)
            # pytestmut: on
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=parent.fd)
