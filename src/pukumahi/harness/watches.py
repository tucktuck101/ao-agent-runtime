"""What a Watch observes: a folder in the workspace or a URL.

An `Observer` looks at the thing once and compares it with the state stored after the previous
poll. The first poll has no previous state, so it only records a baseline: it never reports a
change. A poll that cannot see the thing (folder gone, URL unreachable, HTTP error) raises
`WatchError`: nothing is stored and nothing fires, the next poll tries again.

Folders are polled, not subscribed to: inotify events do not reach the container for edits made
on the Mac. A folder's content is its files' sizes and modification times (the same test `make`
uses); a URL's is the SHA-256 of the response body, with `ETag`/`Last-Modified` used to let the
server answer `304 Not Modified` cheaply.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import aiohttp

# Most of a page's text handed to the Run (the Agent has no other way to see the page).
CONTENT_LIMIT = 20_000
# A page larger than this is not fetched in full: it is an error, not a change.
MAX_BODY = 10 * 1024 * 1024
FETCH_TIMEOUT = 15  # seconds, real time: a network call, not the Agent's clock
LISTED_FILES = 20


class WatchError(Exception):
    """The Watch cannot be created or polled; the message says why."""


@dataclass(frozen=True)
class Observation:
    state: dict[str, Any]  # what to store as the new previous state
    changed: bool  # differs from the previous state (always False for a baseline)
    detail: str = ""  # what changed, told to the Agent at the start of the Run


class Observer(Protocol):
    async def observe(self, trigger: dict[str, Any], previous: dict[str, Any]) -> Observation:
        """`previous` is the stored state, empty before the first poll. Raises `WatchError`."""
        ...


class FolderObserver:
    """A folder inside the workspace. Files are compared by size and modification time;
    symlinks are not followed."""

    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace

    def check(self, folder: str) -> str:
        """The folder as a path relative to the workspace root. Raises `WatchError` if it is
        not an existing folder inside the workspace (after resolving symlinks)."""
        return str(self._resolve(folder).relative_to(self._workspace.resolve()))

    def _resolve(self, folder: str) -> Path:
        root = self._workspace.resolve()
        path = (root / folder).resolve()  # an absolute `folder` replaces the root
        if not path.is_relative_to(root):
            raise WatchError(f"folder is outside the workspace: {folder}")
        if not path.is_dir():
            raise WatchError(f"not a folder in the workspace: {folder}")
        return path

    async def observe(self, trigger: dict[str, Any], previous: dict[str, Any]) -> Observation:
        folder: str = trigger["folder"]
        files = await asyncio.to_thread(lambda: _snapshot(self._resolve(folder)))
        state = {"files": files}
        if not previous:
            return Observation(state, False)
        old: dict[str, list[int]] = previous["files"]
        if files == old:
            return Observation(state, False)
        added = sorted(files.keys() - old.keys())
        removed = sorted(old.keys() - files.keys())
        modified = sorted(n for n in files.keys() & old.keys() if files[n] != old[n])
        lines = [f"The folder `{folder}` changed since the last check."]
        for label, names in (("Added", added), ("Modified", modified), ("Removed", removed)):
            if names:
                lines.append(f"{label}: {_names(names)}")
        return Observation(state, True, "\n".join(lines))


def _snapshot(root: Path) -> dict[str, list[int]]:
    files: dict[str, list[int]] = {}
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                stat = os.lstat(path)
            except OSError:  # deleted between listing and looking
                continue
            files[os.path.relpath(path, root)] = [stat.st_size, stat.st_mtime_ns]
    return files


def _names(names: list[str]) -> str:
    shown = ", ".join(names[:LISTED_FILES])
    return shown if len(names) <= LISTED_FILES else f"{shown} and {len(names) - LISTED_FILES} more"


class UrlObserver:
    """A web page, fetched with a conditional GET. The body's hash decides whether it changed,
    since servers often send no validators or ones that change on every request."""

    @staticmethod
    def check(url: str) -> None:
        """Raises `WatchError` unless `url` is an http(s) URL."""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise WatchError(f"not an http or https URL: {url}")

    async def observe(self, trigger: dict[str, Any], previous: dict[str, Any]) -> Observation:
        url: str = trigger["url"]
        headers = {"User-Agent": "pukumahi-watch"}
        if previous.get("etag"):
            headers["If-None-Match"] = previous["etag"]
        if previous.get("last_modified"):
            headers["If-Modified-Since"] = previous["last_modified"]
        timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT)
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.get(url, headers=headers) as response,
            ):
                if response.status == 304 and previous:
                    return Observation(previous, False)
                if response.status != 200:
                    raise WatchError(f"{url} answered HTTP {response.status}")
                digest = hashlib.sha256()
                head = bytearray()
                size = 0
                async for chunk in response.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > MAX_BODY:
                        raise WatchError(f"{url} is larger than {MAX_BODY // (1024 * 1024)} MiB")
                    digest.update(chunk)
                    head += chunk[: max(0, CONTENT_LIMIT - len(head))]
                state = {
                    "digest": digest.hexdigest(),
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                }
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise WatchError(f"could not fetch {url}: {exc}") from exc
        if not previous or previous["digest"] == state["digest"]:
            return Observation(state, False)
        content = head.decode("utf-8", errors="replace")
        note = f" (first {CONTENT_LIMIT} bytes)" if size > CONTENT_LIMIT else ""
        return Observation(
            state, True, f"The page {url} changed. Its new content{note}:\n\n{content}"
        )
