"""Open a file below a folder without ever following a symbolic link.

`confine` resolves a path before the file is used, and the Tool user (who shares the workspace)
can put a link in its place in between. Opening one component at a time from a folder
descriptor, with `O_NOFOLLOW` on each, means a link that appears after the check is refused
instead of followed, whoever the Agent runs as.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

from pukumahi.harness.tools import ToolError

_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def open_beneath(root: Path, path: Path, flags: int, *, make_parents: bool = False) -> int:
    """A descriptor for `path`, which is below `root`, opened with `flags` (a new file gets mode
    0o666 less the umask, like `open`). With `make_parents`, missing folders are created.
    `ToolError` if a component is a symbolic link; OSError as `open` raises it otherwise."""
    *folders, name = path.relative_to(root).parts or (None,)
    if name is None:
        return os.open(root, flags | os.O_CLOEXEC)  # the root itself
    fd = os.open(root, _DIR)
    try:
        for folder in folders:
            child = _enter(fd, folder, make_parents)
            os.close(fd)
            fd = child
        try:
            return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666, dir_fd=fd)
        except OSError as exc:
            raise _refuse_links(exc, fd, name) from None
    finally:
        os.close(fd)


def _enter(parent: int, name: str, make: bool) -> int:
    """A descriptor for the folder `name` in `parent`."""
    try:
        return os.open(name, _DIR, dir_fd=parent)
    except FileNotFoundError:
        if not make:
            raise
        os.mkdir(name, 0o777, dir_fd=parent)
        return os.open(name, _DIR, dir_fd=parent)
    except OSError as exc:
        raise _refuse_links(exc, parent, name) from None


def _refuse_links(exc: OSError, parent: int, name: str) -> Exception:
    """`exc` from opening `name`, or a `ToolError` if it was refused because it is a link."""
    if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
        try:
            if stat.S_ISLNK(os.lstat(name, dir_fd=parent).st_mode):
                return ToolError(f"refusing to follow a symbolic link at {name}")
        except OSError:
            pass
    return exc
