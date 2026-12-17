"""Memory: what the Agent knows across Threads, as plain Markdown files in one folder.

    <folder>/index.md      short facts, one per line (`- fact`), plus a pointer line
                           `- [topic](topic.md)` for every topic file. Shown to the model on
                           every model call.
    <folder>/<topic>.md    detail that does not belong in the index; read on demand.

The person may edit the files by hand. The Agent changes them only through `remember` and
`forget` (the `remember`/`forget` Tools and the client API operations both call this class), so
those two are the only writers. Every write replaces a file atomically, and writes are
serialised.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

INDEX = "index.md"
_POINTER = re.compile(r"^[-*]\s+\[[^\]]*\]\(([^)/]+)\.md\)")


class MemoryRejected(Exception):
    """The request cannot be done (empty fact, nothing matches, ambiguous match, unknown topic).
    The message says why and is shown to the person or the model."""


@dataclass(frozen=True)
class MemoryView:
    """All of Memory: the index text and every topic file by topic name."""

    index: str
    topics: dict[str, str]


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _fact_text(line: str) -> str | None:
    """The fact on a line, or None for blank lines, headings and topic pointers."""
    s = line.strip()
    if not s or s.startswith("#") or _POINTER.match(s):
        return None
    if s[:2] in ("- ", "* "):
        s = s[2:]
    return _one_line(s) or None


def _slug(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower().removesuffix(".md")).strip("-")
    if not slug or slug == INDEX.removesuffix(".md"):
        raise MemoryRejected(f"invalid topic name: {topic!r}")
    return slug


class Memory:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = asyncio.Lock()

    # Reading

    def index_text(self) -> str:
        """The index (empty if there is none yet). Small file, read synchronously."""
        try:
            return (self.folder / INDEX).read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def prompt_section(self) -> str:
        """The part of the system prompt that carries Memory: the index, rebuilt on every model
        call so changes (the Agent's, or the person's edits) apply at once."""
        index = self.index_text().strip() or "(empty)"
        return (
            "# Memory\n\n"
            "Your Memory is a folder of Markdown notes that persists across Threads. Its index "
            "is below: these are facts you already know, and the topic files it links to hold "
            "more detail (read one with `read_memory` when it is relevant). Save new facts with "
            "`remember` and drop wrong or outdated ones with `forget`. Never claim to remember "
            "something you did not save.\n\n"
            f"<memory-index>\n{index}\n</memory-index>"
        )

    async def view(self) -> MemoryView:
        return await asyncio.to_thread(self._view)

    async def read_topic(self, topic: str) -> str:
        """Raises `MemoryRejected` for an unknown topic."""
        return await asyncio.to_thread(self._read_topic, topic)

    # Writing

    async def remember(self, fact: str, topic: str | None = None) -> str:
        """Save `fact` to the index, or to the topic file `topic` (created, and listed in the
        index, if new). Returns what was done. Raises `MemoryRejected`."""
        line = _fact_text(fact)
        if line is None:
            raise MemoryRejected("fact must be a non-empty sentence")
        name = _slug(topic) if topic else None
        async with self._lock:
            return await asyncio.to_thread(self._remember, line, name)

    async def forget(self, fact: str) -> str:
        """Remove the stored fact that `fact` identifies: an exact match (ignoring case and
        spacing), else the one fact that contains it. Returns what was removed. Raises
        `MemoryRejected` if nothing matches or several different facts do."""
        needle = _norm(_fact_text(fact) or "")
        if not needle:
            raise MemoryRejected("fact must be a non-empty sentence")
        async with self._lock:
            return await asyncio.to_thread(self._forget, needle)

    # Implementation (blocking; run in a thread)

    def _topic_files(self) -> dict[str, Path]:
        try:
            paths = sorted(self.folder.glob("*.md"))
        except OSError:
            return {}
        return {p.stem: p for p in paths if p.name != INDEX and p.is_file()}

    def _view(self) -> MemoryView:
        topics = {name: p.read_text(encoding="utf-8") for name, p in self._topic_files().items()}
        return MemoryView(self.index_text(), topics)

    def _read_topic(self, topic: str) -> str:
        files = self._topic_files()
        name = topic.removesuffix(".md")
        if name not in files:
            with contextlib.suppress(MemoryRejected):
                name = _slug(topic)
        if name not in files:
            known = ", ".join(files) or "none yet"
            raise MemoryRejected(f"no such topic: {topic} (topics: {known})")
        return files[name].read_text(encoding="utf-8")

    def _write(self, name: str, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=f".{name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.folder / name)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise

    def _remember(self, line: str, topic: str | None) -> str:
        filename = INDEX if topic is None else f"{topic}.md"
        text = self._read(filename)
        if topic is not None and not text:
            text = f"# {topic.replace('-', ' ').capitalize()}\n\n"
        if any(_norm(f) == _norm(line) for f in map(_fact_text, text.splitlines()) if f):
            return f"Already remembered: {line}"
        self._write(filename, _with_line(text, f"- {line}"))
        if topic is not None:
            index = self._read(INDEX)
            if f"]({topic}.md)" not in index:
                self._write(INDEX, _with_line(index, f"- [{topic}]({topic}.md)"))
        where = "" if topic is None else f" (topic: {topic})"
        return f"Remembered{where}: {line}"

    def _forget(self, needle: str) -> str:
        names = [INDEX, *(p.name for p in self._topic_files().values())]
        files = {name: self._read(name).splitlines() for name in names}
        hits: list[tuple[str, int, str]] = []  # (file, line number, fact)
        for name, lines in files.items():
            for number, raw in enumerate(lines):
                fact = _fact_text(raw)
                if fact is not None and needle in _norm(fact):
                    hits.append((name, number, fact))
        exact = [h for h in hits if _norm(h[2]) == needle]
        chosen = exact or hits
        distinct = {_norm(h[2]): h[2] for h in chosen}
        if not distinct:
            raise MemoryRejected("nothing in Memory matches that")
        if len(distinct) > 1:
            listed = "; ".join(distinct.values())
            raise MemoryRejected(f"that matches {len(distinct)} facts, be more specific: {listed}")
        (key, fact), *_ = distinct.items()
        removed: dict[str, set[int]] = {}
        for name, number, hit in chosen:
            if _norm(hit) == key:
                removed.setdefault(name, set()).add(number)
        remaining = {
            name: [raw for i, raw in enumerate(lines) if i not in removed.get(name, ())]
            for name, lines in files.items()
        }
        # A topic file left with no facts is deleted, with its pointer in the index.
        emptied = [
            name.removesuffix(".md")
            for name in removed
            if name != INDEX and not any(_fact_text(raw) for raw in remaining[name])
        ]
        remaining[INDEX] = [raw for raw in remaining[INDEX] if not _points_to(raw, emptied)]
        if remaining[INDEX] != files[INDEX]:
            self._write(INDEX, _join(remaining[INDEX]))
        for name in removed:
            if name == INDEX:
                continue
            if name.removesuffix(".md") in emptied:
                (self.folder / name).unlink()
            else:
                self._write(name, _join(remaining[name]))
        return f"Forgot: {fact}"

    def _read(self, name: str) -> str:
        try:
            return (self.folder / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""


def _points_to(line: str, topics: list[str]) -> bool:
    m = _POINTER.match(line.strip())
    return m is not None and m[1] in topics


def _with_line(text: str, line: str) -> str:
    if text and not text.endswith("\n"):
        text += "\n"
    return f"{text}{line}\n"


def _join(lines: list[str]) -> str:
    return "\n".join(lines) + "\n" if lines else ""
