"""An exclusive lock on a directory, held between gateseal processes.

This module, managed_files and the fetch stop in sources are the only places
that hold code for one operating system. On Linux and macOS the lock is flock
on the directory itself, opened without following a link. Windows cannot lock
a directory, so there the lock is a byte of a file in the user's temporary
directory, named by the directory's resolved path.
"""

import contextlib
import hashlib
import os
import sys
import tempfile
import time
from collections.abc import Generator
from pathlib import Path

from gateseal.managed_files import BINARY, open_directory
from gateseal.paths import resolved

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

RETRY_SECONDS = 0.05  # pytestmut: skip -- only Windows waits
"""How long a waiting lock on Windows sleeps before it tries again."""


@contextlib.contextmanager
def exclusive(directory: Path, *, wait: bool) -> Generator[None]:
    """Hold directory's lock until the block ends.

    With wait, wait for another process to release it. Without, raise
    BlockingIOError while another process holds it. directory must be an
    ordinary directory, or open_directory refuses it.
    """
    with open_directory(directory) as opened:
        if opened.fd is None:  # pytestmut: skip -- only Windows has no handle
            with _file_lock(opened.path, wait):
                yield
            return
        if sys.platform != "win32":
            fcntl.flock(opened.fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


# pytestmut: off -- only Windows runs it
@contextlib.contextmanager
def _file_lock(directory: Path, wait: bool) -> Generator[None]:
    """Lock the first byte of directory's lock file, as Windows allows."""
    if sys.platform == "win32":
        folder = Path(tempfile.gettempdir()) / "gateseal-locks"
        folder.mkdir(exist_ok=True)
        key = os.path.normcase(resolved(directory)).encode()
        name = folder / hashlib.sha256(key).hexdigest()
        descriptor = os.open(name, os.O_RDWR | os.O_CREAT | BINARY, 0o600)
        try:
            while True:
                try:
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if not wait:
                        raise BlockingIOError(str(exc)) from exc
                    time.sleep(RETRY_SECONDS)
            try:
                yield
            finally:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)


# pytestmut: on
