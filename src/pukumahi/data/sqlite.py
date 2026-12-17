"""SQLite implementation of `Storage`. The only module allowed to import `sqlite3`.

One connection, used from a worker thread and serialised by a lock, so the event loop never
blocks on disk. Schema changes are numbered entries in `MIGRATIONS`, applied in order at open
and tracked with `PRAGMA user_version`.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pukumahi.data.storage import (
    Approval,
    ApprovalAnswer,
    ApprovalNotFound,
    ApprovalNotPending,
    ApprovalState,
    OutMessage,
    StoredMessage,
    Thread,
    ThreadNotFound,
    ThreadSummary,
    WorkItem,
    WorkKind,
)
from pukumahi.harness.messages import Message, UserMessage, message_from_dict, message_to_dict

if TYPE_CHECKING:
    from collections.abc import Iterator

# Append new migrations; never edit one that has shipped.
MIGRATIONS: list[str] = [
    """
    CREATE TABLE threads (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX messages_by_thread ON messages(thread_id, id);
    CREATE TABLE work_in (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done', 'failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX work_in_by_status ON work_in(status, id);
    """,
    # Messages out (#6) and read state: a Thread is unread while it has Messages out newer
    # than `last_read_out_id`.
    """
    CREATE TABLE messages_out (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL,
        delivered_at TEXT
    );
    CREATE INDEX messages_out_undelivered ON messages_out(id) WHERE delivered_at IS NULL;
    CREATE INDEX messages_out_by_thread ON messages_out(thread_id, id);
    ALTER TABLE threads ADD COLUMN last_read_out_id INTEGER NOT NULL DEFAULT 0;
    """,
    # Approvals (#7). A parked Run has no work item: answering queues an `approval` item.
    """
    CREATE TABLE approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'denied', 'dropped')),
        answer TEXT,
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        call_id TEXT,
        subject TEXT NOT NULL,
        created_at TEXT NOT NULL,
        answered_at TEXT
    );
    CREATE INDEX approvals_by_thread ON approvals(thread_id, id);
    ALTER TABLE work_in ADD COLUMN approval_id INTEGER REFERENCES approvals(id);
    """,
]


def _ts(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class SqliteStorage:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    @classmethod
    async def open(cls, path: Path) -> SqliteStorage:
        def connect() -> sqlite3.Connection:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            _migrate(conn)
            return conn

        return cls(await asyncio.to_thread(connect))

    async def close(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._conn.close)

    async def _run[T](self, fn: Callable[[sqlite3.Connection], T]) -> T:
        async with self._lock:
            op = asyncio.ensure_future(asyncio.to_thread(fn, self._conn))
            try:
                return await asyncio.shield(op)
            finally:
                # A cancelled caller must not release the lock while the thread is still using
                # the connection: `close()` would then close it mid-query.
                if not op.done():
                    await asyncio.wait({op})

    # Threads and messages

    async def get_thread(self, thread_id: str) -> Thread | None:
        def op(conn: sqlite3.Connection) -> Thread | None:
            row = conn.execute(
                "SELECT id, created_at, updated_at FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
            return _thread(row) if row else None

        return await self._run(op)

    async def list_messages(self, thread_id: str) -> list[StoredMessage]:
        def op(conn: sqlite3.Connection) -> list[StoredMessage]:
            rows = conn.execute(
                "SELECT id, thread_id, body, created_at FROM messages"
                " WHERE thread_id = ? ORDER BY id",
                (thread_id,),
            ).fetchall()
            return [_stored_message(r) for r in rows]

        return await self._run(op)

    async def append_message(
        self, thread_id: str, message: Message, now: datetime
    ) -> StoredMessage:
        def op(conn: sqlite3.Connection) -> StoredMessage:
            with _transaction(conn):
                return _insert_message(conn, thread_id, message, now)

        return await self._run(op)

    async def list_threads(self) -> list[ThreadSummary]:
        def op(conn: sqlite3.Connection) -> list[ThreadSummary]:
            rows = conn.execute(
                "SELECT t.id, t.created_at, t.updated_at,"
                " EXISTS (SELECT 1 FROM messages_out o"
                "         WHERE o.thread_id = t.id AND o.id > t.last_read_out_id),"
                " m.id, m.thread_id, m.body, m.created_at"
                " FROM threads t JOIN messages m"
                "  ON m.id = (SELECT MAX(id) FROM messages WHERE thread_id = t.id)"
                " ORDER BY t.updated_at DESC, m.id DESC"
            ).fetchall()
            return [ThreadSummary(_thread(r), bool(r[3]), _stored_message(r[4:])) for r in rows]

        return await self._run(op)

    async def mark_thread_read(self, thread_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            cursor = conn.execute(
                "UPDATE threads SET last_read_out_id = COALESCE("
                " (SELECT MAX(id) FROM messages_out WHERE thread_id = threads.id), 0)"
                " WHERE id = ?",
                (thread_id,),
            )
            if cursor.rowcount == 0:
                raise ThreadNotFound(thread_id)

        await self._run(op)

    # Messages out

    async def enqueue_out(
        self, thread_id: str, kind: str, payload: dict[str, Any], now: datetime
    ) -> OutMessage:
        def op(conn: sqlite3.Connection) -> OutMessage:
            if conn.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone() is None:
                raise ThreadNotFound(thread_id)
            cursor = conn.execute(
                "INSERT INTO messages_out (thread_id, kind, payload, created_at)"
                " VALUES (?, ?, ?, ?)",
                (thread_id, kind, json.dumps(payload), _ts(now)),
            )
            assert cursor.lastrowid is not None
            return OutMessage(cursor.lastrowid, thread_id, kind, payload, now)

        return await self._run(op)

    async def list_undelivered_out(self) -> list[OutMessage]:
        def op(conn: sqlite3.Connection) -> list[OutMessage]:
            rows = conn.execute(
                "SELECT id, thread_id, kind, payload, created_at FROM messages_out"
                " WHERE delivered_at IS NULL ORDER BY id"
            ).fetchall()
            return [OutMessage(r[0], r[1], r[2], json.loads(r[3]), _dt(r[4])) for r in rows]

        return await self._run(op)

    async def ack_out(self, ids: Sequence[int], now: datetime) -> None:
        def op(conn: sqlite3.Connection) -> None:
            with _transaction(conn):
                conn.executemany(
                    "UPDATE messages_out SET delivered_at = ?"
                    " WHERE id = ? AND delivered_at IS NULL",
                    [(_ts(now), i) for i in ids],
                )

        await self._run(op)

    # Approvals

    async def create_approval(
        self,
        thread_id: str,
        kind: str,
        message_id: int,
        call_id: str | None,
        subject: dict[str, Any],
        now: datetime,
    ) -> Approval:
        def op(conn: sqlite3.Connection) -> Approval:
            if conn.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone() is None:
                raise ThreadNotFound(thread_id)
            cursor = conn.execute(
                "INSERT INTO approvals (thread_id, kind, state, message_id, call_id, subject,"
                " created_at) VALUES (?, ?, 'pending', ?, ?, ?, ?)",
                (thread_id, kind, message_id, call_id, json.dumps(subject), _ts(now)),
            )
            assert cursor.lastrowid is not None
            return Approval(
                id=cursor.lastrowid,
                thread_id=thread_id,
                kind=kind,
                state="pending",
                answer=None,
                message_id=message_id,
                call_id=call_id,
                subject=subject,
                created_at=now,
                answered_at=None,
            )

        return await self._run(op)

    async def get_approval(self, approval_id: int) -> Approval | None:
        def op(conn: sqlite3.Connection) -> Approval | None:
            return _get_approval(conn, approval_id)

        return await self._run(op)

    async def find_tool_approval(
        self, thread_id: str, message_id: int, call_id: str
    ) -> Approval | None:
        def op(conn: sqlite3.Connection) -> Approval | None:
            row = conn.execute(
                _APPROVAL_COLUMNS + " WHERE thread_id = ? AND message_id = ? AND kind = 'tool'"
                " AND call_id = ? ORDER BY id DESC LIMIT 1",
                (thread_id, message_id, call_id),
            ).fetchone()
            return _approval(row) if row else None

        return await self._run(op)

    async def list_approvals(
        self, thread_id: str | None = None, *, pending_only: bool = True
    ) -> list[Approval]:
        def op(conn: sqlite3.Connection) -> list[Approval]:
            where, args = [], []
            if thread_id is not None:
                where.append("thread_id = ?")
                args.append(thread_id)
            if pending_only:
                where.append("state = 'pending'")
            sql = _APPROVAL_COLUMNS + (" WHERE " + " AND ".join(where) if where else "")
            rows = conn.execute(sql + " ORDER BY id", args).fetchall()
            return [_approval(r) for r in rows]

        return await self._run(op)

    async def answer_approval(
        self, approval_id: int, answer: ApprovalAnswer, now: datetime
    ) -> Approval:
        state: ApprovalState = "denied" if answer == "deny" else "approved"

        def op(conn: sqlite3.Connection) -> Approval:
            with _transaction(conn):
                approval = _pending_approval(conn, approval_id)
                conn.execute(
                    "UPDATE approvals SET state = ?, answer = ?, answered_at = ? WHERE id = ?",
                    (state, answer, _ts(now), approval_id),
                )
                conn.execute(
                    "INSERT INTO work_in (kind, thread_id, message_id, approval_id, status,"
                    " created_at, updated_at) VALUES ('approval', ?, ?, ?, 'pending', ?, ?)",
                    (approval.thread_id, approval.message_id, approval_id, _ts(now), _ts(now)),
                )
                return replace(approval, state=state, answer=answer, answered_at=now)

        return await self._run(op)

    async def drop_approval(self, approval_id: int, now: datetime) -> Approval:
        def op(conn: sqlite3.Connection) -> Approval:
            with _transaction(conn):
                approval = _pending_approval(conn, approval_id)
                conn.execute(
                    "UPDATE approvals SET state = 'dropped', answered_at = ? WHERE id = ?",
                    (_ts(now), approval_id),
                )
                return replace(approval, state="dropped", answered_at=now)

        return await self._run(op)

    # Work in

    async def submit_chat(self, thread_id: str | None, text: str, now: datetime) -> StoredMessage:
        def op(conn: sqlite3.Connection) -> StoredMessage:
            with _transaction(conn):
                tid = thread_id
                if tid is None:
                    tid = secrets.token_hex(6)
                    conn.execute(
                        "INSERT INTO threads (id, created_at, updated_at) VALUES (?, ?, ?)",
                        (tid, _ts(now), _ts(now)),
                    )
                stored = _insert_message(conn, tid, UserMessage(text), now)
                conn.execute(
                    "INSERT INTO work_in (kind, thread_id, message_id, status, created_at,"
                    " updated_at) VALUES ('chat', ?, ?, 'pending', ?, ?)",
                    (tid, stored.id, _ts(now), _ts(now)),
                )
                return stored

        return await self._run(op)

    async def claim_next_work(self, now: datetime) -> WorkItem | None:
        def op(conn: sqlite3.Connection) -> WorkItem | None:
            with _transaction(conn):
                row = conn.execute(
                    "SELECT id, kind, thread_id, message_id, attempts, approval_id FROM work_in"
                    " WHERE status = 'pending' ORDER BY id LIMIT 1"
                ).fetchone()
                if row is None:
                    return None
                conn.execute(
                    "UPDATE work_in SET status = 'running', attempts = attempts + 1,"
                    " updated_at = ? WHERE id = ?",
                    (_ts(now), row[0]),
                )
                return WorkItem(
                    id=row[0],
                    kind=cast(WorkKind, row[1]),
                    thread_id=row[2],
                    message_id=row[3],
                    attempts=row[4] + 1,
                    approval_id=row[5],
                )

        return await self._run(op)

    async def complete_work(self, work_id: int, now: datetime) -> None:
        await self._set_work_status(work_id, "done", None, now)

    async def fail_work(self, work_id: int, error: str, now: datetime) -> None:
        await self._set_work_status(work_id, "failed", error, now)

    async def _set_work_status(
        self, work_id: int, status: str, error: str | None, now: datetime
    ) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE work_in SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, _ts(now), work_id),
            )

        await self._run(op)


def _migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;")


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _insert_message(
    conn: sqlite3.Connection, thread_id: str, message: Message, now: datetime
) -> StoredMessage:
    if conn.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone() is None:
        raise ThreadNotFound(thread_id)
    cursor = conn.execute(
        "INSERT INTO messages (thread_id, body, created_at) VALUES (?, ?, ?)",
        (thread_id, json.dumps(message_to_dict(message)), _ts(now)),
    )
    conn.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (_ts(now), thread_id))
    assert cursor.lastrowid is not None
    return StoredMessage(id=cursor.lastrowid, thread_id=thread_id, message=message, created_at=now)


_APPROVAL_COLUMNS = (
    "SELECT id, thread_id, kind, state, answer, message_id, call_id, subject, created_at,"
    " answered_at FROM approvals"
)


def _get_approval(conn: sqlite3.Connection, approval_id: int) -> Approval | None:
    row = conn.execute(_APPROVAL_COLUMNS + " WHERE id = ?", (approval_id,)).fetchone()
    return _approval(row) if row else None


def _pending_approval(conn: sqlite3.Connection, approval_id: int) -> Approval:
    approval = _get_approval(conn, approval_id)
    if approval is None:
        raise ApprovalNotFound(approval_id)
    if approval.state != "pending":
        raise ApprovalNotPending(approval_id, approval.state)
    return approval


def _approval(row: Any) -> Approval:
    return Approval(
        id=row[0],
        thread_id=row[1],
        kind=row[2],
        state=row[3],
        answer=row[4],
        message_id=row[5],
        call_id=row[6],
        subject=json.loads(row[7]),
        created_at=_dt(row[8]),
        answered_at=_dt(row[9]) if row[9] else None,
    )


def _thread(row: Any) -> Thread:
    return Thread(id=row[0], created_at=_dt(row[1]), updated_at=_dt(row[2]))


def _stored_message(row: Any) -> StoredMessage:
    return StoredMessage(
        id=row[0],
        thread_id=row[1],
        message=message_from_dict(json.loads(row[2])),
        created_at=_dt(row[3]),
    )
