"""Done when 9: every Slash command matches a plain-language request, against real containers.

Two Agents run side by side from the same starting state. On one the person types each Slash
command into `pukumahi send`; on the other they ask for the same thing in plain language and
the scripted model answers by calling the matching Tool. After every step what the person
could see must be the same on both. (`tests/test_command_parity.py` runs the same comparison
in-process, including the error variants; this is the container-level check. `/new`, `/open`
and `/help` only navigate or explain and have no plain-language twin.)
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from e2e.stack import Stack, eventually, send_until_failed
from pukumahi.client import AgentClient, AgentError
from pukumahi.data.storage import Approval
from pukumahi.harness.messages import AssistantMessage

CAT = "The operator's cat is called Miso."
TEA = "Likes tea."

type Ids = dict[str, str]
type Rule = dict[str, Any]


@dataclass(frozen=True)
class Case:
    name: str
    slash: Callable[[Ids], list[str]]  # arguments of `pukumahi send`
    request: str  # what the person says instead
    rules: Callable[[Ids], list[Rule]]  # how the scripted model answers it (`user` is added)
    observe: Callable[[AgentClient, Ids, str], Awaitable[object]]  # `shown` = what they were told


async def memory_state(client: AgentClient, ids: Ids, shown: str) -> object:
    view = await client.get_memory()
    return (view.index, view.topics)


async def tasks_state(client: AgentClient, ids: Ids, shown: str) -> object:
    ignored = {"at", "tz"}  # when a Timer fires and the zone differ by run, not by command
    return [
        (
            t.kind,
            t.prompt,
            t.status,
            {k: v for k, v in t.trigger.items() if k not in ignored},
            t.ask_before_run,
            t.skip_if_pending,
        )
        for t in await client.list_tasks()
    ]


async def shown_miso(client: AgentClient, ids: Ids, shown: str) -> object:
    return "Miso" in shown


async def shown_tasks(client: AgentClient, ids: Ids, shown: str) -> object:
    return re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d\S*", "<time>", shown)


async def inbox_state(client: AgentClient, ids: Ids, shown: str) -> object:
    listed = {s.thread.id for s in await client.list_threads()}
    readable = []
    for key in ("keep", "archive", "delete"):
        try:
            await client.get_thread(ids[key])
            readable.append(True)
        except AgentError:
            readable.append(False)
    return ([ids[k] in listed for k in ("keep", "archive", "delete")], readable)


async def retried_state(client: AgentClient, ids: Ids, shown: str) -> object:
    async def settled() -> bool:
        view = await client.get_thread(ids["failing"])
        return not view.thread.failed and "fixed" in str(view.messages[-1].message)

    return await eventually(settled, what="the retried Thread to finish")


def call(name: str, arguments: dict[str, Any]) -> list[Rule]:
    return [
        {"after": 0, "call": {"name": name, "arguments": arguments}},
        {"after": 1, "reply": "Done."},
    ]


CASES = [
    Case(
        "remember",
        slash=lambda ids: ["send", f"/remember {CAT}"],
        request="remember that the cat is called Miso",
        rules=lambda ids: call("remember", {"fact": CAT}),
        observe=memory_state,
    ),
    Case(
        "remember-another",
        slash=lambda ids: ["send", f"/remember {TEA}"],
        request="remember that the operator likes tea",
        rules=lambda ids: call("remember", {"fact": TEA}),
        observe=memory_state,
    ),
    Case(
        "memory",
        slash=lambda ids: ["send", "/memory"],
        request="what do you remember?",
        rules=lambda ids: [{"system": "Miso", "reply": "I remember Miso."}, {"reply": "Nothing."}],
        observe=shown_miso,
    ),
    Case(
        "forget",
        slash=lambda ids: ["send", "/forget cat is called MISO"],
        request="forget about the cat",
        rules=lambda ids: call("forget", {"fact": "cat is called MISO"}),
        observe=memory_state,
    ),
    Case(
        "schedule",
        slash=lambda ids: ["send", "/schedule 0 8 * * 1-5 check X"],
        request="every weekday at 8, check X",
        rules=lambda ids: call("create_schedule", {"cron": "0 8 * * 1-5", "prompt": "check X"}),
        observe=tasks_state,
    ),
    Case(
        "schedule-asking-first",
        slash=lambda ids: ["send", "/schedule --ask 0 9 * * 1-5 check Y"],
        request="every weekday at 9, check Y, but ask me first",
        rules=lambda ids: call(
            "create_schedule", {"cron": "0 9 * * 1-5", "prompt": "check Y", "ask_before_run": True}
        ),
        observe=tasks_state,
    ),
    Case(
        "list",
        slash=lambda ids: ["send", "/list"],
        request="what is scheduled?",
        rules=lambda ids: [
            {"after": 0, "call": {"name": "list_tasks", "arguments": {}}},
            {"after": 1, "reply": "{result}"},
        ],
        observe=shown_tasks,
    ),
    Case(
        "cancel",
        slash=lambda ids: ["send", "/cancel 1"],
        request="cancel the weekday check of X",
        rules=lambda ids: call("cancel_task", {"id": 1}),
        observe=tasks_state,
    ),
    Case(
        "timer",
        slash=lambda ids: ["send", "/timer 30m do Z"],
        request="in half an hour, do Z",
        rules=lambda ids: call("create_timer", {"prompt": "do Z", "in_seconds": 1800}),
        observe=tasks_state,
    ),
    Case(
        "watch",
        slash=lambda ids: ["send", "/watch notes 10m summarise what changed"],
        request="watch the notes folder every 10 minutes and summarise what changed",
        rules=lambda ids: call(
            "create_watch",
            {"prompt": "summarise what changed", "interval_seconds": 600, "folder": "notes"},
        ),
        observe=tasks_state,
    ),
    Case(
        "archive",
        slash=lambda ids: ["send", "/archive", "--thread", ids["archive"]],
        request="archive the archive thread",
        rules=lambda ids: call("archive_thread", {"thread_id": ids["archive"]}),
        observe=inbox_state,
    ),
    Case(
        "delete",
        slash=lambda ids: ["send", "/delete", "--thread", ids["delete"]],
        request="delete the delete thread",
        rules=lambda ids: call("delete_thread", {"thread_id": ids["delete"]}),
        observe=inbox_state,
    ),
    Case(
        "retry",
        slash=lambda ids: ["send", f"/retry {ids['failing']}"],
        request="retry the failed thread",
        rules=lambda ids: call("retry_thread", {"thread_id": ids["failing"]}),
        observe=retried_state,
    ),
]


@dataclass
class Lane:
    stack: Stack
    client: AgentClient
    ids: Ids

    def script(self, cases: list[Case], *, failing: bool) -> None:
        rules: list[Rule] = []
        for case in cases:
            for rule in case.rules(self.ids):
                rules.append({"user": re.escape(case.request), **rule})
        rules.append(
            {"user": "this will fail", "fail": "quota"}
            if failing
            else {"user": "this will fail", "reply": "fixed"}
        )
        self.stack.write_script(rules)


async def start_lane(stack: Stack) -> Lane:
    stack.write_script([{"user": "this will fail", "fail": "quota"}])
    (stack.workspace / "notes").mkdir(exist_ok=True)
    client = stack.client()
    ids: Ids = {"failing": (await send_until_failed(client, "this will fail")).thread_id}
    for key in ("keep", "archive", "delete", "chatter"):
        ids[key] = (await client.send(f"the {key} thread")).thread_id
    return Lane(stack, client, ids)


async def by_slash(lane: Lane, case: Case) -> str:
    result = await asyncio.to_thread(lane.stack.cli, *case.slash(lane.ids))
    return result.stdout.strip() or result.stderr.strip()


async def by_request(lane: Lane, case: Case) -> str:
    client = lane.client
    chatter = lane.ids["chatter"]
    sent = await client.send_message(case.request, chatter)
    if case.name in ("delete", "watch"):  # asks first when the model does it
        approval = await eventually(lambda: _first_approval(client), within=30)
        await client.answer_approval(approval.id, "once")
    await eventually(lambda: _replied_after(client, chatter, sent.message_id))
    if case.name == "delete":
        return ""
    last = (await client.get_thread(chatter)).messages[-1].message
    assert isinstance(last, AssistantMessage)
    return last.text


async def _first_approval(client: AgentClient) -> Approval | None:
    approvals = await client.list_approvals()
    return approvals[0] if approvals else None


async def _replied_after(client: AgentClient, thread_id: str, message_id: int) -> bool:
    """The model has finished answering the request."""
    view = await client.get_thread(thread_id)
    last = view.messages[-1]
    return (
        last.id > message_id
        and isinstance(last.message, AssistantMessage)
        and last.message.stop_reason == "stop"
    )


async def test_9_every_slash_command_matches_a_plain_language_request(
    stack: Stack, second_stack: Stack
) -> None:
    slash_lane = await start_lane(stack)
    request_lane = await start_lane(second_stack)
    try:
        slash_lane.script([], failing=True)
        request_lane.script(CASES, failing=True)
        for case in CASES:
            if case.name == "retry":
                for lane in (slash_lane, request_lane):  # the model works again
                    assert await _failed(lane)
                slash_lane.script([], failing=False)
                request_lane.script(CASES, failing=False)

            shown_by_slash = await by_slash(slash_lane, case)
            shown_by_request = await by_request(request_lane, case)
            seen_by_slash = await case.observe(slash_lane.client, slash_lane.ids, shown_by_slash)
            seen_by_request = await case.observe(
                request_lane.client, request_lane.ids, shown_by_request
            )
            assert seen_by_slash == seen_by_request, case.name
            if case.name == "list":
                assert "check X" in json.dumps(seen_by_slash)  # not two empty answers
    finally:
        await slash_lane.client.close()
        await request_lane.client.close()


async def _failed(lane: Lane) -> bool:
    return (await lane.client.get_thread(lane.ids["failing"])).thread.failed
