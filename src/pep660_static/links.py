"""File-system primitives that work on every system without special rights: links with their
fallbacks, the atomic generation switch, removal that never follows links, the lock, safe replace."""

import contextlib
import os
import shutil
import stat
import sys
import time
from collections.abc import Iterator

# One refusal of a symbolic link is enough for the whole process. PEP660_STATIC_LINKS=fallback
# simulates the refusal so the fallback chain is tested off Windows.
MOUNT_POINT = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT: a junction, which can look like a folder
_symlinks = os.environ.get("PEP660_STATIC_LINKS") != "fallback"


def _symlink(src: str, dst: str, is_dir: bool) -> bool:
    global _symlinks
    if _symlinks:
        try:
            os.symlink(src, dst, target_is_directory=is_dir)
            return True
        except OSError:
            _symlinks = False
    return False


def _junction(src: str, dst: str) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(os.path.abspath(src), dst)
    else:  # simulated off Windows
        os.symlink(os.path.abspath(src), dst, target_is_directory=True)


def link(src: str, dst: str) -> bool:
    """Make `dst` show `src`. True when `dst` is a hard link or a copy: the original must be watched."""
    is_dir = os.path.isdir(src)
    if _symlink(src, dst, is_dir):
        return False
    if is_dir:
        _junction(src, dst)
        return False
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return True


def switch(target: str, path: str) -> None:
    """Point the link `path` at the folder `target` in one step."""
    tmp = path + ".new"
    if os.path.lexists(tmp):
        remove(tmp)
    if not _symlink(target, tmp, True):
        _junction(target, tmp)
    try:
        os.replace(tmp, path)
    except OSError:  # Windows cannot replace a link to a folder: remove the old one, then rename
        if os.path.lexists(path):
            remove(path)
        os.rename(tmp, path)


def remove(path: str) -> None:
    """Delete `path`; links and junctions are unlinked, never traversed."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == MOUNT_POINT:
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    elif stat.S_ISDIR(st.st_mode):
        for name in os.listdir(path):
            remove(os.path.join(path, name))
        os.rmdir(path)
    else:
        os.unlink(path)


def write(path: str, data: str) -> None:
    """Replace a generated file in one step, retrying for about a second while another process holds it."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


@contextlib.contextmanager
def lock(path: str, wait: float = 0.0) -> Iterator[bool]:
    """Exclusive lock: yields False when another process still holds it after `wait` seconds (default: no
    wait, as Python's start-up must never block)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    deadline = time.monotonic() + wait
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
        yield True
    finally:
        os.close(fd)
