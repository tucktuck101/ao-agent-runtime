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
    PLAIN_RUNS,
    Approval,
    ApprovalAnswer,
    ApprovalKind,
    ApprovalNotFound,
    ApprovalNotPending,
    ApprovalState,
    Firing,
    OutKind,
    OutMessage,
    RunOptions,
    StoredMessage,
    Task,
    TaskKind,
    TaskNotActive,
    TaskNotFound,
    TaskStatus,
    Thread,
    ThreadNotFailed,
    ThreadNotFound,
    ThreadSummary,
    WorkItem,
    WorkKind,
)
from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolResultMessage,
    UserMessage,
    message_from_dict,
    message_to_dict,
)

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
    # Tasks and Runs (#9). `next_due_at` is NULL once a Task has nothing left to do.
    """
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        prompt TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'done', 'cancelled')),
        trigger TEXT NOT NULL,
        next_due_at TEXT,
        created_at TEXT NOT NULL,
        last_run_at TEXT,
        run_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX tasks_due ON tasks(next_due_at) WHERE status = 'active';
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        fired_at TEXT NOT NULL
    );
    """,
    # Retries and resume (#12): `not_before` holds a failed item back until its retry wait is
    # over, and `front` puts an interrupted item ahead of the queue. SQLite cannot change a CHECK,
    # so the table is rebuilt.
    """
    CREATE TABLE work_in_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        status TEXT NOT NULL
            CHECK (status IN ('pending', 'running', 'done', 'failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        not_before TEXT,
        front INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO work_in_new
        (id, kind, thread_id, message_id, status, attempts, error, created_at, updated_at)
        SELECT id, kind, thread_id, message_id, status, attempts, error, created_at, updated_at
        FROM work_in;
    DROP TABLE work_in;
    ALTER TABLE work_in_new RENAME TO work_in;
    CREATE INDEX work_in_by_status ON work_in(status, id);
    CREATE INDEX work_in_by_thread ON work_in(thread_id, id);
    """,
    # Archive (#13): an archived Thread is hidden from the Inbox until the person writes in it.
    """
    ALTER TABLE threads ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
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
    # Watches (#10): what the last poll saw, as JSON ('{}' until the baseline is taken).
    "ALTER TABLE tasks ADD COLUMN state TEXT NOT NULL DEFAULT '{}';",
    # Ask before each Run (#11).
    """
    ALTER TABLE tasks ADD COLUMN ask_before_run INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tasks ADD COLUMN skip_if_pending INTEGER NOT NULL DEFAULT 0;
    """,
]

# 1 when the Thread's latest work is in the dead letter. `{t}` is the threads table alias.
_FAILED = (
    "COALESCE((SELECT w.status = 'failed' FROM work_in w"
    " WHERE w.thread_id = {t}.id ORDER BY w.id DESC LIMIT 1), 0)"
)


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
                f"SELECT id, created_at, updated_at, {_FAILED.format(t='threads')}"
                " FROM threads WHERE id = ?",
                (thread_id,),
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
                f" {_FAILED.format(t='t')},"
                " EXISTS (SELECT 1 FROM messages_out o"
                "         WHERE o.thread_id = t.id AND o.id > t.last_read_out_id),"
                " m.id, m.thread_id, m.body, m.created_at"
                " FROM threads t JOIN messages m"
                "  ON m.id = (SELECT MAX(id) FROM messages WHERE thread_id = t.id)"
                " WHERE t.archived = 0"
                " ORDER BY t.updated_at DESC, m.id DESC"
            ).fetchall()
            return [ThreadSummary(_thread(r), bool(r[4]), _stored_message(r[5:])) for r in rows]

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

    async def archive_thread(self, thread_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            cursor = conn.execute("UPDATE threads SET archived = 1 WHERE id = ?", (thread_id,))
            if cursor.rowcount == 0:
                raise ThreadNotFound(thread_id)

        await self._run(op)

    async def delete_thread(self, thread_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            # Messages, Work in and Messages out go with it (ON DELETE CASCADE).
            cursor = conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
            if cursor.rowcount == 0:
                raise ThreadNotFound(thread_id)

        await self._run(op)

    # Messages out

    async def enqueue_out(
        self, thread_id: str, kind: OutKind, payload: dict[str, Any], now: datetime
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
            return [
                OutMessage(r[0], r[1], cast(OutKind, r[2]), json.loads(r[3]), _dt(r[4]))
                for r in rows
            ]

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

    # Tasks and Runs

    async def create_task(
        self,
        kind: TaskKind,
        prompt: str,
        trigger: dict[str, Any],
        next_due_at: datetime,
        now: datetime,
        options: RunOptions = PLAIN_RUNS,
    ) -> Task:
        def op(conn: sqlite3.Connection) -> Task:
            cursor = conn.execute(
                "INSERT INTO tasks (kind, prompt, status, trigger, next_due_at, created_at,"
                " ask_before_run, skip_if_pending) VALUES (?, ?, 'active', ?, ?, ?, ?, ?)",
                (
                    kind,
                    prompt,
                    json.dumps(trigger),
                    _ts(next_due_at),
                    _ts(now),
                    options.ask_before_run,
                    options.skip_if_pending,
                ),
            )
            assert cursor.lastrowid is not None
            return Task(
                cursor.lastrowid,
                kind,
                prompt,
                "active",
                trigger,
                next_due_at,
                now,
                None,
                0,
                options=options,
            )

        return await self._run(op)

    # Approvals

    async def create_approval(
        self,
        thread_id: str,
        kind: ApprovalKind,
        message_id: int,
        call_id: str | None,
        subject: dict[str, Any],
        now: datetime,
    ) -> Approval:
        def op(conn: sqlite3.Connection) -> Approval:
            return _insert_approval(conn, thread_id, kind, message_id, call_id, subject, now)

        return await self._run(op)

    async def get_task(self, task_id: int) -> Task | None:
        def op(conn: sqlite3.Connection) -> Task | None:
            return _get_task(conn, task_id)

        return await self._run(op)

    async def list_tasks(self) -> list[Task]:
        def op(conn: sqlite3.Connection) -> list[Task]:
            rows = conn.execute(
                f"SELECT {_TASK_COLUMNS} FROM tasks WHERE status = 'active' ORDER BY id"
            ).fetchall()
            return [_task(r) for r in rows]

        return await self._run(op)

    async def cancel_task(self, task_id: int) -> Task:
        def op(conn: sqlite3.Connection) -> Task:
            with _transaction(conn):
                task = _get_task(conn, task_id)
                if task is None:
                    raise TaskNotFound(task_id)
                if task.status != "active":
                    raise TaskNotActive(task_id, task.status)
                conn.execute(
                    "UPDATE tasks SET status = 'cancelled', next_due_at = NULL WHERE id = ?",
                    (task_id,),
                )
                return replace(task, status="cancelled", next_due_at=None)

        return await self._run(op)

    async def due_tasks(self, now: datetime) -> list[Task]:
        def op(conn: sqlite3.Connection) -> list[Task]:
            rows = conn.execute(
                f"SELECT {_TASK_COLUMNS} FROM tasks WHERE status = 'active'"
                " AND next_due_at <= ? ORDER BY next_due_at, id",
                (_ts(now),),
            ).fetchall()
            return [_task(r) for r in rows]

        return await self._run(op)

    async def next_due_at(self) -> datetime | None:
        def op(conn: sqlite3.Connection) -> datetime | None:
            row = conn.execute(
                "SELECT MIN(next_due_at) FROM tasks WHERE status = 'active'"
            ).fetchone()
            return _dt(row[0]) if row[0] else None

        return await self._run(op)

    async def fire_task(
        self,
        task: Task,
        now: datetime,
        next_due_at: datetime | None,
        *,
        state: dict[str, Any] | None = None,
        prompt: str | None = None,
        replace_note: str = "",
    ) -> Firing | None:
        def op(conn: sqlite3.Connection) -> Firing | None:
            with _transaction(conn):
                current = _get_task(conn, task.id)
                if (
                    current is None
                    or current.status != "active"
                    or (current.next_due_at != task.next_due_at)
                ):
                    return None
                waiting = _pending_approvals_of_runs(conn, task.id)
                if waiting and current.skip_if_pending:
                    _move_task_on(conn, task, None, next_due_at, state)
                    return None
                dropped = []
                for old in waiting:
                    dropped.append(_drop_approval(conn, old.id, now))
                    if old.call_id is not None:  # the Run stopped at a Tool call: answer it
                        result = ToolResultMessage(
                            old.call_id, old.subject["tool"], replace_note, is_error=True
                        )
                        _insert_message(conn, old.thread_id, result, now)
                    note = AssistantMessage((TextBlock(replace_note),))
                    _insert_message(conn, old.thread_id, note, now)
                thread_id = _insert_thread(conn, now)
                stored = _insert_message(conn, thread_id, UserMessage(prompt or task.prompt), now)
                approval = None
                if current.ask_before_run:
                    subject = {"summary": f"run task #{task.id}: {task.prompt}", "task_id": task.id}
                    approval = _insert_approval(
                        conn, thread_id, "run", stored.id, None, subject, now
                    )
                else:
                    _insert_work(conn, "run", thread_id, stored.id, now)
                run_id = conn.execute(
                    "INSERT INTO runs (task_id, thread_id, fired_at) VALUES (?, ?, ?)",
                    (task.id, thread_id, _ts(now)),
                ).lastrowid
                assert run_id is not None
                _move_task_on(conn, task, now, next_due_at, state)
                return Firing(run_id, task.id, thread_id, approval, tuple(dropped))

        return await self._run(op)

    async def enqueue_run(self, thread_id: str, message_id: int, now: datetime) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            with _transaction(conn):
                queued = conn.execute(
                    "SELECT 1 FROM work_in WHERE kind = 'run' AND thread_id = ? AND message_id = ?",
                    (thread_id, message_id),
                ).fetchone()
                if queued is not None:
                    return False
                _insert_work(conn, "run", thread_id, message_id, now)
                return True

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
                return _drop_approval(conn, approval_id, now)

        return await self._run(op)

    async def reschedule_task(
        self, task: Task, next_due_at: datetime, state: dict[str, Any] | None = None
    ) -> bool:
        def op(conn: sqlite3.Connection) -> bool:
            with _transaction(conn):
                current = _get_task(conn, task.id)
                if (
                    current is None
                    or current.status != "active"
                    or current.next_due_at != task.next_due_at
                ):
                    return False
                conn.execute(
                    "UPDATE tasks SET next_due_at = ?, state = COALESCE(?, state) WHERE id = ?",
                    (_ts(next_due_at), json.dumps(state) if state is not None else None, task.id),
                )
                return True

        return await self._run(op)

    # Work in

    async def submit_chat(self, thread_id: str | None, text: str, now: datetime) -> StoredMessage:
        def op(conn: sqlite3.Connection) -> StoredMessage:
            with _transaction(conn):
                tid = thread_id if thread_id is not None else _insert_thread(conn, now)
                stored = _insert_message(conn, tid, UserMessage(text), now)
                conn.execute("UPDATE threads SET archived = 0 WHERE id = ?", (tid,))
                _insert_work(conn, "chat", tid, stored.id, now)
                return stored

        return await self._run(op)

    async def claim_next_work(self, now: datetime) -> WorkItem | None:
        def op(conn: sqlite3.Connection) -> WorkItem | None:
            with _transaction(conn):
                row = conn.execute(
                    "SELECT id, kind, thread_id, message_id, attempts, approval_id FROM work_in w"
                    " WHERE status = 'pending' AND (not_before IS NULL OR not_before <= ?)"
                    " AND (kind = 'approval' OR NOT EXISTS ("
                    "  SELECT 1 FROM approvals a WHERE a.thread_id = w.thread_id"
                    "  AND (a.state = 'pending' OR a.id IN (SELECT approval_id FROM work_in r"
                    "   WHERE r.thread_id = w.thread_id AND r.kind = 'approval'"
                    "   AND r.status IN ('pending', 'running')))))"
                    " ORDER BY front DESC, id LIMIT 1",
                    (_ts(now),),
                ).fetchone()
                if row is None:
                    return None
                conn.execute(
                    "UPDATE work_in SET status = 'running', attempts = attempts + 1,"
                    " not_before = NULL, front = 0, updated_at = ? WHERE id = ?",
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

    async def retry_work(
        self, work_id: int, error: str, not_before: datetime, now: datetime
    ) -> None:
        def op(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE work_in SET status = 'pending', error = ?, not_before = ?,"
                " updated_at = ? WHERE id = ?",
                (error, _ts(not_before), _ts(now), work_id),
            )

        await self._run(op)

    async def next_retry_at(self) -> datetime | None:
        def op(conn: sqlite3.Connection) -> datetime | None:
            row = conn.execute(
                "SELECT MIN(not_before) FROM work_in WHERE status = 'pending'"
            ).fetchone()
            return _dt(row[0]) if row[0] else None

        return await self._run(op)

    async def retry_failed(self, thread_id: str, now: datetime) -> WorkItem:
        def op(conn: sqlite3.Connection) -> WorkItem:
            with _transaction(conn):
                if (
                    conn.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone()
                    is None
                ):
                    raise ThreadNotFound(thread_id)
                row = conn.execute(
                    "SELECT kind, message_id, status, approval_id FROM work_in"
                    " WHERE thread_id = ? ORDER BY id DESC LIMIT 1",
                    (thread_id,),
                ).fetchone()
                if row is None or row[2] != "failed":
                    raise ThreadNotFailed(thread_id)
                cursor = conn.execute(
                    "INSERT INTO work_in (kind, thread_id, message_id, approval_id, status,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                    (row[0], thread_id, row[1], row[3], _ts(now), _ts(now)),
                )
                assert cursor.lastrowid is not None
                return WorkItem(
                    cursor.lastrowid, cast(WorkKind, row[0]), thread_id, row[1], 0, row[3]
                )

        return await self._run(op)

    async def requeue_interrupted(self, now: datetime) -> list[WorkItem]:
        def op(conn: sqlite3.Connection) -> list[WorkItem]:
            with _transaction(conn):
                rows = conn.execute(
                    "SELECT id, kind, thread_id, message_id, attempts FROM work_in"
                    " WHERE status = 'running' ORDER BY id"
                ).fetchall()
                conn.execute(
                    "UPDATE work_in SET status = 'pending', front = 1,"
                    " attempts = MAX(attempts - 1, 0), updated_at = ? WHERE status = 'running'",
                    (_ts(now),),
                )
                return [
                    WorkItem(r[0], cast(WorkKind, r[1]), r[2], r[3], max(r[4] - 1, 0)) for r in rows
                ]

        return await self._run(op)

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


def _insert_thread(conn: sqlite3.Connection, now: datetime) -> str:
    thread_id = secrets.token_hex(6)
    conn.execute(
        "INSERT INTO threads (id, created_at, updated_at) VALUES (?, ?, ?)",
        (thread_id, _ts(now), _ts(now)),
    )
    return thread_id


def _insert_work(
    conn: sqlite3.Connection, kind: WorkKind, thread_id: str, message_id: int, now: datetime
) -> None:
    conn.execute(
        "INSERT INTO work_in (kind, thread_id, message_id, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'pending', ?, ?)",
        (kind, thread_id, message_id, _ts(now), _ts(now)),
    )


_TASK_COLUMNS = (
    "id, kind, prompt, status, trigger, next_due_at, created_at, last_run_at, run_count, state,"
    " ask_before_run, skip_if_pending"
)


def _move_task_on(
    conn: sqlite3.Connection,
    task: Task,
    ran_at: datetime | None,
    next_due_at: datetime | None,
    state: dict[str, Any] | None,
) -> None:
    """A firing is over: the Task is next due at `next_due_at` (None: done). `ran_at` is when a
    Run started; None for a firing that was skipped."""
    conn.execute(
        "UPDATE tasks SET status = ?, next_due_at = ?, state = COALESCE(?, state),"
        " last_run_at = COALESCE(?, last_run_at), run_count = run_count + ? WHERE id = ?",
        (
            "active" if next_due_at else "done",
            _ts(next_due_at) if next_due_at else None,
            json.dumps(state) if state is not None else None,
            _ts(ran_at) if ran_at else None,
            1 if ran_at else 0,
            task.id,
        ),
    )


def _pending_approvals_of_runs(conn: sqlite3.Connection, task_id: int) -> list[Approval]:
    """The Task's Runs that are waiting for the person (to approve their start, or a Tool call
    they made), oldest first."""
    rows = conn.execute(
        _APPROVAL_COLUMNS + " WHERE state = 'pending' AND thread_id IN"
        " (SELECT thread_id FROM runs WHERE task_id = ?) ORDER BY id",
        (task_id,),
    ).fetchall()
    return [_approval(r) for r in rows]


def _insert_approval(
    conn: sqlite3.Connection,
    thread_id: str,
    kind: ApprovalKind,
    message_id: int,
    call_id: str | None,
    subject: dict[str, Any],
    now: datetime,
) -> Approval:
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


def _drop_approval(conn: sqlite3.Connection, approval_id: int, now: datetime) -> Approval:
    approval = _pending_approval(conn, approval_id)
    conn.execute(
        "UPDATE approvals SET state = 'dropped', answered_at = ? WHERE id = ?",
        (_ts(now), approval_id),
    )
    return replace(approval, state="dropped", answered_at=now)


def _get_task(conn: sqlite3.Connection, task_id: int) -> Task | None:
    row = conn.execute(f"SELECT {_TASK_COLUMNS} FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _task(row) if row else None


def _task(row: Any) -> Task:
    return Task(
        id=row[0],
        kind=cast(TaskKind, row[1]),
        prompt=row[2],
        status=cast(TaskStatus, row[3]),
        trigger=json.loads(row[4]),
        next_due_at=_dt(row[5]) if row[5] else None,
        created_at=_dt(row[6]),
        last_run_at=_dt(row[7]) if row[7] else None,
        run_count=row[8],
        state=json.loads(row[9]),
        options=RunOptions(bool(row[10]), bool(row[11])),
    )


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
        kind=cast(ApprovalKind, row[2]),
        state=row[3],
        answer=row[4],
        message_id=row[5],
        call_id=row[6],
        subject=json.loads(row[7]),
        created_at=_dt(row[8]),
        answered_at=_dt(row[9]) if row[9] else None,
    )


def _thread(row: Any) -> Thread:
    """From a row starting `id, created_at, updated_at, failed`."""
    return Thread(id=row[0], created_at=_dt(row[1]), updated_at=_dt(row[2]), failed=bool(row[3]))


def _stored_message(row: Any) -> StoredMessage:
    return StoredMessage(
        id=row[0],
        thread_id=row[1],
        message=message_from_dict(json.loads(row[2])),
        created_at=_dt(row[3]),
    )
