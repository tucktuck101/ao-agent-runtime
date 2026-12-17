"""A file the Agent rereads every time it needs it (`agent.yaml`, `permissions.yaml`).

The file is read on every `get()` and parsed only when its text changed. Comparing text rather
than mtime/inode means editors that replace the file, and edits within one timestamp tick, are
all picked up, and it works on a bind-mounted folder where a read just after a host-side edit
may briefly see truncated content (the next call after it settles picks up the real file).
A problem with the file is logged once, not on every call.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)


class FileProblem(Exception):
    """The file cannot be used as it is; the message names the file and says why."""


class ReloadingFile[T]:
    """`parse(text)` turns the file's text into the value (raising `FileProblem` if the whole
    file is unusable; it may call `report` for a part it skips). While the file is unusable the
    value is `fallback`, or the last good value if there is no fallback. `missing` is the text
    a file that does not exist counts as (None: a missing file is a problem). `consequence`
    ends each logged problem: what the Agent does instead."""

    def __init__(
        self,
        path: Path,
        parse: Callable[[str], T],
        consequence: str,
        *,
        value: T,
        text: str | None = None,
        fallback: T | None = None,
        missing: str | None = None,
    ) -> None:
        self.path = path
        self._parse = parse
        self._consequence = consequence
        self._value = value
        self._text = text
        self._fallback = fallback
        self._missing = missing
        self._reported: set[str] = set()
        self._seen: set[str] = set()

    def get(self) -> T:
        self._seen = set()
        try:
            self._reload()
        except FileProblem as problem:
            self.report(str(problem))
            if self._fallback is not None:
                self._value, self._text = self._fallback, None
        self._reported &= self._seen  # a problem that is gone is reported again if it returns
        return self._value

    def report(self, problem: str) -> None:
        """Log a problem the first time it is seen, not on every call."""
        self._seen.add(problem)
        if problem not in self._reported:
            self._reported.add(problem)
            log.warning("%s; %s", problem, self._consequence)

    def _reload(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            if self._missing is None:
                raise FileProblem(f"{self.path}: cannot read: {exc.strerror}") from exc
            text = self._missing
        except (OSError, UnicodeDecodeError) as exc:
            raise FileProblem(
                f"{self.path}: cannot read: {getattr(exc, 'strerror', None) or exc}"
            ) from exc
        if text != self._text:
            self._value = self._parse(text)
            if self._text is not None:
                log.info("%s reloaded", self.path)
            self._text = text
