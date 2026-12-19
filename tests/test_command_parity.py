"""Every Slash command does exactly what its plain-language request does (spec #2, story 75).

One row of `CASES` per command. Each row is played twice on a fresh Agent with the same starting
state: once as the Slash command through `pukumahi send`, once as a plain-language request
through the scripted model, which answers the request by calling the matching Tool. The test
asserts that `observe` sees the same thing afterwards. The person says yes to any Approval the
request asks for: a Watch the model creates asks them to confirm its interval, `/watch` does not.

TO ADD A COMMAND (#9 /schedule /timer /list /cancel, #12 /retry, #10/#11 /watch ...):
append a `Case`:
  - `prepare`: optional extra starting state (called with the `Scene`; the same Agent state
    must come out for both runs, so use the client API, not the model);
  - `slash`: the `pukumahi send` arguments (use `scene.target` for the Thread acted on);
  - `request` + `steps`: the plain-language message and the provider script that answers it
    (usually `CallTool(...)` then a closing sentence);
  - `observe`: what the operator can see afterwards, normalised so that it does not contain
    IDs, timestamps or reply wording (compare state, not prose), unless the prose is the point
    (`/memory`: `run.shown`).
Commands that only navigate or explain (`/new`, `/open`, `/help`) change nothing and have no
plain-language request; the TUI and `send` tests cover them.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from pukumahi.client import AgentError
from pukumahi.harness.messages import AssistantMessage, ToolResultMessage
from pukumahi.harness.provider import Context
from pukumahi.harness.providers.fake import CallTool, Fail, Step
from tests.support import AgentHarness, eventually, send_approving

CAT = "The operator's cat is called Miso."
TEA = "Likes tea."


@dataclass(frozen=True)
class Scene:
    """The starting state both runs share: an unrelated Thread and the Thread acted on."""

    harness: AgentHarness
    other: str
    target: str


@dataclass(frozen=True)
class Run:
    """What the person was told, and whether it worked."""

    shown: str
    ok: bool


@dataclass(frozen=True)
class Case:
    name: str
    slash: Callable[[Scene], list[str]]  # arguments of `pukumahi send`
    request: str
    steps: Callable[[Scene], list[Step]]
    observe: Callable[[Scene, Run], Awaitable[object]]
    prepare: Callable[[Scene], Awaitable[None]] | None = None
    # The slash run replies from the model by itself (e.g. `/retry` runs the Thread again): its
    # script, and the Thread the plain-language request is written in (default: the target).
    slash_script: Callable[[Scene], list[Step]] | None = None
    request_in: Callable[[Scene], str] | None = None


async def memory_state(scene: Scene, run: Run) -> object:
    view = await scene.harness.client.get_memory()
    return (view.index, view.topics, run.ok)


async def inbox_state(scene: Scene, run: Run) -> object:
    """Which of the two Threads the Inbox lists and which can still be read; other Threads'
    text is the same in both runs, the target's is not (the plain run talks in it)."""
    client = scene.harness.client
    listed = {s.thread.id: s for s in await client.list_threads()}
    readable = []
    for thread_id in (scene.other, scene.target):
        try:
            await client.get_thread(thread_id)
            readable.append(True)
        except AgentError:
            readable.append(False)
    return (
        scene.other in listed,
        scene.target in listed,
        readable,
        run.ok,
    )


async def tasks_state(scene: Scene, run: Run) -> object:
    tasks = await scene.harness.client.list_tasks()
    return (
        [
            (
                (t.id, t.kind, t.prompt, t.status, t.trigger, t.next_due_at),
                (t.ask_before_run, t.skip_if_pending),
            )
            for t in tasks
        ],
        run.ok,
    )


async def one_schedule(scene: Scene) -> None:
    await scene.harness.client.create_schedule("0 8 * * 1-5", "check X")


def last_tool_result(context: Context) -> str:
    """The text of the Tool result the model has just been given."""
    result = context.messages[-1]
    assert isinstance(result, ToolResultMessage)
    return result.text


async def two_facts(scene: Scene) -> None:
    await scene.harness.client.remember(CAT)
    await scene.harness.client.remember(TEA)


def memory_index(context: Context) -> str:
    """The Memory index as the model was shown it."""
    found = re.search(r"<memory-index>\n(.*)\n</memory-index>", context.system_prompt, re.DOTALL)
    assert found is not None
    return found[1]


async def shown_text(scene: Scene, run: Run) -> object:
    return (run.shown, run.ok)


async def failed_target(scene: Scene) -> None:
    h = scene.harness
    h.provider.add(Fail("quota"), Fail("quota"), Fail("quota"))
    result = await h.elapsing(h.client.send("this will fail", scene.target))
    assert result.error == "quota"


async def retried_state(scene: Scene, run: Run) -> object:
    """The target Thread once the second run of its work has finished."""
    client = scene.harness.client

    async def settled() -> bool:
        view = await client.get_thread(scene.target)
        return not view.thread.failed and any(
            isinstance(m.message, AssistantMessage) and m.message.text == "fixed"
            for m in view.messages
        )

    await eventually(settled)
    return (await settled(), run.ok)


CASES = [
    Case(
        "remember",
        slash=lambda s: ["send", f"/remember {CAT}"],
        request=f"remember that {CAT}",
        steps=lambda s: [CallTool("remember", {"fact": CAT}), "Noted."],
        observe=memory_state,
    ),
    Case(
        "forget",
        prepare=two_facts,
        slash=lambda s: ["send", "/forget cat is called MISO"],
        request="forget about the cat",
        steps=lambda s: [CallTool("forget", {"fact": "cat is called MISO"}), "Forgotten."],
        observe=memory_state,
    ),
    Case(
        "forget-something-never-saved",
        prepare=two_facts,
        slash=lambda s: ["send", "/forget unicorns"],
        request="forget about unicorns",
        steps=lambda s: [CallTool("forget", {"fact": "unicorns"}), "I had nothing about that."],
        observe=memory_state,
    ),
    Case(
        "memory",
        prepare=two_facts,
        slash=lambda s: ["send", "/memory"],
        request="what do you remember?",
        steps=lambda s: [memory_index],
        observe=shown_text,
    ),
    Case(
        "schedule",
        slash=lambda s: ["send", "/schedule 0 8 * * 1-5 check X"],
        request="every weekday at 8, check X",
        steps=lambda s: [
            CallTool("create_schedule", {"cron": "0 8 * * 1-5", "prompt": "check X"}),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "schedule-with-a-bad-cron",
        slash=lambda s: ["send", '/schedule "61 * * * *" check X'],
        request="at minute 61 of every hour, check X",
        steps=lambda s: [
            CallTool("create_schedule", {"cron": "61 * * * *", "prompt": "check X"}),
            "That is not a valid time.",
        ],
        observe=tasks_state,
    ),
    Case(
        "timer",
        slash=lambda s: ["send", "/timer 30m do Y"],
        request="in half an hour, do Y",
        steps=lambda s: [
            CallTool("create_timer", {"prompt": "do Y", "in_seconds": 1800}),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "watch",
        slash=lambda s: ["send", "/watch notes 10m summarise what changed"],
        request="watch the notes folder every 10 minutes and summarise what changed",
        steps=lambda s: [
            CallTool(
                "create_watch",
                {"prompt": "summarise what changed", "interval_seconds": 600, "folder": "notes"},
            ),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "schedule-asking-first",
        slash=lambda s: ["send", "/schedule --ask --skip-if-pending 0 8 * * 1-5 check X"],
        request="every weekday at 8, check X, but ask me first and skip it if I have not answered",
        steps=lambda s: [
            CallTool(
                "create_schedule",
                {
                    "cron": "0 8 * * 1-5",
                    "prompt": "check X",
                    "ask_before_run": True,
                    "skip_if_pending": True,
                },
            ),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "timer-asking-first",
        slash=lambda s: ["send", "/timer --ask 30m do Y"],
        request="in half an hour, do Y, but ask me before running it",
        steps=lambda s: [
            CallTool(
                "create_timer", {"prompt": "do Y", "in_seconds": 1800, "ask_before_run": True}
            ),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "watch-asking-first",
        slash=lambda s: ["send", "/watch --ask notes 10m summarise what changed"],
        request="watch the notes folder every 10 minutes, ask me before each run",
        steps=lambda s: [
            CallTool(
                "create_watch",
                {
                    "prompt": "summarise what changed",
                    "interval_seconds": 600,
                    "folder": "notes",
                    "ask_before_run": True,
                },
            ),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "timer-skipping-when-pending",
        slash=lambda s: ["send", "/timer --skip-if-pending 30m do Y"],
        request="in half an hour, do Y, and skip it if the last one is pending",
        steps=lambda s: [
            CallTool(
                "create_timer", {"prompt": "do Y", "in_seconds": 1800, "skip_if_pending": True}
            ),
            "Created.",
        ],
        observe=tasks_state,
    ),
    Case(
        "list",
        prepare=one_schedule,
        slash=lambda s: ["send", "/list"],
        request="what is scheduled?",
        steps=lambda s: [CallTool("list_tasks", {}), last_tool_result],
        observe=shown_text,
    ),
    Case(
        "cancel",
        prepare=one_schedule,
        slash=lambda s: ["send", "/cancel 1"],
        request="cancel the weekday check",
        steps=lambda s: [CallTool("cancel_task", {"id": 1}), "Cancelled."],
        observe=tasks_state,
    ),
    Case(
        "cancel-unknown-task",
        prepare=one_schedule,
        slash=lambda s: ["send", "/cancel 99"],
        request="cancel task 99",
        steps=lambda s: [CallTool("cancel_task", {"id": 99}), "There is no such task."],
        observe=tasks_state,
    ),
    Case(
        "retry",
        prepare=failed_target,
        slash=lambda s: ["send", "/retry", "--thread", s.target],
        slash_script=lambda s: ["fixed"],
        request="retry the failed thread",
        request_in=lambda s: s.other,
        steps=lambda s: [
            CallTool("retry_thread", {"thread_id": s.target}),
            "Retrying.",
            "fixed",
        ],
        observe=retried_state,
    ),
    Case(
        "retry-with-the-thread-given",
        prepare=failed_target,
        slash=lambda s: ["send", f"/retry {s.target}"],
        slash_script=lambda s: ["fixed"],
        request="retry the failed thread",
        request_in=lambda s: s.other,
        steps=lambda s: [
            CallTool("retry_thread", {"thread_id": s.target}),
            "Retrying.",
            "fixed",
        ],
        observe=retried_state,
    ),
    Case(
        "archive",
        slash=lambda s: ["send", "/archive", "--thread", s.target],
        request="archive this thread",
        steps=lambda s: [CallTool("archive_thread", {"thread_id": s.target}), "Archived."],
        observe=inbox_state,
    ),
    Case(
        "archive-unknown-thread",
        slash=lambda s: ["send", "/archive", "--thread", "nosuchthread"],
        request="archive thread nosuchthread",
        steps=lambda s: [CallTool("archive_thread", {"thread_id": "nosuchthread"}), "No such."],
        observe=inbox_state,
    ),
    Case(
        "delete",
        slash=lambda s: ["send", "/delete", "--thread", s.target],
        request="delete this thread",
        steps=lambda s: [CallTool("delete_thread", {"thread_id": s.target}), "Deleted."],
        observe=inbox_state,
    ),
    Case(
        "delete-unknown-thread",
        slash=lambda s: ["send", "/delete", "--thread", "nosuchthread"],
        request="delete thread nosuchthread",
        steps=lambda s: [CallTool("delete_thread", {"thread_id": "nosuchthread"}), "No such."],
        observe=inbox_state,
    ),
]


async def start_scene(root: Path) -> Scene:
    await asyncio.to_thread(root.mkdir)
    harness = AgentHarness(root)
    await asyncio.to_thread((harness.workspace / "notes").mkdir, parents=True)
    await harness.start()
    harness.provider.add("kept", "hello")
    other = (await harness.client.send("keep me")).thread_id
    target = (await harness.client.send("the thread to act on")).thread_id
    return Scene(harness, other, target)


async def failed_tool_calls(scene: Scene) -> bool:
    """Did a Tool call fail in the target Thread? (False if the Thread is gone.)"""
    try:
        view = await scene.harness.client.get_thread(scene.target)
    except AgentError:
        return False
    return any(
        isinstance(m.message, ToolResultMessage) and m.message.is_error for m in view.messages
    )


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_slash_command_and_plain_language_request_have_the_same_outcome(
    case: Case, tmp_path: Path
) -> None:
    by_slash = await start_scene(tmp_path / "slash")
    by_request = await start_scene(tmp_path / "request")
    try:
        for scene in (by_slash, by_request):
            if case.prepare is not None:
                await case.prepare(scene)
        if case.slash_script is not None:
            by_slash.harness.provider.add(*case.slash_script(by_slash))
        calls_before = len(by_slash.harness.provider.calls)

        result = await by_slash.harness.cli(*case.slash(by_slash))
        slash_run = Run(result.stdout.strip() or result.stderr.strip(), result.code == 0)
        if case.slash_script is None:
            assert len(by_slash.harness.provider.calls) == calls_before  # not a chat

        by_request.harness.provider.add(*case.steps(by_request))
        reply = await send_approving(
            by_request.harness,
            case.request,
            by_request.target if case.request_in is None else case.request_in(by_request),
        )
        request_run = Run(
            reply.text.strip(), reply.error is None and not await failed_tool_calls(by_request)
        )

        assert await case.observe(by_slash, slash_run) == await case.observe(
            by_request, request_run
        )
    finally:
        await by_slash.harness.stop()
        await by_request.harness.stop()
