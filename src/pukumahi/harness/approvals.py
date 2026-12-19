"""Approvals: the person's say over a step of a Run before the Agent takes it.

A Run asks by posting an Approval in its Thread and parking (a Tool call that no Permission
allows, or one whose Tool asks the person every time (`Tool.confirm`); or, for a Task that asks
first, the start of the Run). The Approval is shown inline to any CLI on the Thread and sent to
the Inbox as a Message out. The person's answer queues the Run's resumption as Work in; the Run
itself is the Agent's business (`Agent._handle`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from pukumahi.data.storage import (
    Approval,
    ApprovalAnswer,
    ApprovalKind,
    ApprovalNotFound,
    ApprovalNotPending,
    Storage,
    WorkItem,
)
from pukumahi.harness.clock import Clock
from pukumahi.harness.events import APPROVAL_REQUESTED, APPROVAL_RESOLVED, EventBus
from pukumahi.harness.messages import AssistantMessage, TextBlock, ToolCall
from pukumahi.harness.outbox import Outbox
from pukumahi.harness.permissions import Allowed, Ask, Permissions, Refused, Rule
from pukumahi.harness.tools import Allow, Block, Decision, Park, Tool, ToolError
from pukumahi.harness.wire import approval_event

# The Permission each "always" answer adds: the key in a tool Approval's subject holding its rule.
_RULE_KEY: dict[ApprovalAnswer, str] = {
    "always": "always_rule",
    "always_pattern": "always_pattern_rule",
}


class AlwaysAllowUnavailable(Exception):
    """ "Always allow" (exact or as a pattern) was chosen for an Approval that cannot become
    that Permission."""

    def __init__(self, approval_id: int, answer: ApprovalAnswer = "always") -> None:
        if answer == "always_pattern":
            message = f"no pattern can be always allowed for approval {approval_id}"
        else:
            message = f"approval {approval_id} cannot be always allowed"
        super().__init__(f"{message}; approve it once")
        self.approval_id = approval_id


class Approvals:
    """`wake` is called when an answer queues work, so the worker picks it up."""

    def __init__(
        self,
        storage: Storage,
        events: EventBus,
        clock: Clock,
        outbox: Outbox,
        permissions: Permissions,
        wake: Callable[[], None],
    ) -> None:
        self._storage = storage
        self._events = events
        self._clock = clock
        self._outbox = outbox
        self._permissions = permissions
        self._wake = wake
        self._answering = asyncio.Lock()

    async def post(
        self,
        thread_id: str,
        kind: ApprovalKind,
        message_id: int,
        subject: dict[str, Any],
        call_id: str | None = None,
    ) -> Approval:
        """Ask the person to approve a step in the Thread: store it pending, show it inline to
        any CLI on the Thread and send it to the Inbox with a Notification. The caller parks
        the Run until `answer` queues its resumption. `subject["summary"]` is the one line the
        Notification shows. Raises `ThreadNotFound`."""
        approval = await self._storage.create_approval(
            thread_id, kind, message_id, call_id, subject, self._clock.now()
        )
        await self.announce(approval)
        return approval

    async def announce(self, approval: Approval) -> None:
        """Tell the CLIs about a pending Approval (it is already stored)."""
        self._events.publish(approval_event(APPROVAL_REQUESTED, approval))
        summary = approval.subject.get("summary", "")
        await self._outbox.send(
            approval.thread_id, "approval", {"approval_id": approval.id, "summary": summary}
        )

    async def answer(self, approval_id: int, answer: ApprovalAnswer) -> Approval:
        """The person's answer. `always` first adds the exact Permission to `permissions.yaml`,
        `always_pattern` the pattern one the Approval offered (`always_pattern_rule`). The
        Run resumes through Work in (`deny`: it ends). Raises `ApprovalNotFound`,
        `ApprovalNotPending`, `AlwaysAllowUnavailable`, `PermissionsError`."""
        async with self._answering:
            approval = await self._storage.get_approval(approval_id)
            if approval is None:
                raise ApprovalNotFound(approval_id)
            if approval.state != "pending":
                raise ApprovalNotPending(approval_id, approval.state)
            if (rule_key := _RULE_KEY.get(answer)) is not None:
                rule = approval.subject.get(rule_key)
                if rule is None:
                    raise AlwaysAllowUnavailable(approval_id, answer)
                await asyncio.to_thread(self._permissions.append, Rule(**rule))
            approval = await self._storage.answer_approval(approval_id, answer, self._clock.now())
        self._wake()
        await self.settle(approval)
        return approval

    async def drop(self, approval_id: int, note: str) -> Approval:
        """Withdraw a pending Approval nobody answered (a newer one replaces it): nothing
        resumes, and `note` is added to its Thread so the person sees what happened.
        Raises `ApprovalNotFound`, `ApprovalNotPending`."""
        async with self._answering:
            approval = await self._storage.drop_approval(approval_id, self._clock.now())
            await self._storage.append_message(
                approval.thread_id, AssistantMessage((TextBlock(note),)), self._clock.now()
            )
        await self.settle(approval)
        return approval

    async def settle(self, approval: Approval) -> None:
        """An Approval is no longer pending: tell the CLIs, and stop replaying its Notification."""
        self._events.publish(approval_event(APPROVAL_RESOLVED, approval))
        stale = [
            out.id
            for out in await self._outbox.undelivered()
            if out.kind == "approval" and out.payload["approval_id"] == approval.id
        ]
        await self._outbox.acknowledge(stale)

    async def gate(self, item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        """Allow a call a Permission covers; otherwise park it on an Approval (asking once
        per call: after a restart or a resume the same Approval is found again)."""
        if (earlier := await self._earlier_answer(item, call)) is not None:
            return earlier
        verdict = self._permissions.check(call)
        if isinstance(verdict, Allowed):
            return Allow()
        if isinstance(verdict, Refused):
            return Block(verdict.reason)
        assert isinstance(verdict, Ask)
        always = verdict.always.to_dict() if verdict.always else None
        pattern = verdict.always_pattern.to_dict() if verdict.always_pattern else None
        return await self._ask(item, call, verdict.summary, always, pattern)

    async def confirm(self, item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        """For a Tool with `confirm`: park the call on an Approval whatever the Permissions say
        (none can be given ahead of time, so "always allow" is not offered). Arguments that
        could not run are not asked about: the model gets the error."""
        assert tool.confirm is not None
        if (earlier := await self._earlier_answer(item, call)) is not None:
            return earlier
        try:
            summary = tool.confirm(call.arguments)
        except ToolError as exc:
            return Block(str(exc))
        return await self._ask(item, call, summary, None, None)

    async def _earlier_answer(self, item: WorkItem, call: ToolCall) -> Decision | None:
        """What an Approval already asked for this call decides, if there is one."""
        asked = await self._storage.find_tool_approval(item.thread_id, item.message_id, call.id)
        if asked is None or not _is_about(asked, call):
            return None  # the id is the model's to choose; an Approval covers its own call only
        if asked.state == "pending":
            return Park(asked.id)
        if asked.state == "approved":
            return Allow()
        return Block(
            f"Denied by the operator: {asked.subject['summary']}. The Run ended.",
            end_run=True,
        )

    async def _ask(
        self,
        item: WorkItem,
        call: ToolCall,
        summary: str,
        always_rule: dict[str, str] | None,
        always_pattern_rule: dict[str, str] | None,
    ) -> Park:
        subject = {
            "tool": call.name,
            "arguments": call.arguments,
            "summary": summary,
            "always_rule": always_rule,
            "always_pattern_rule": always_pattern_rule,
        }
        approval = await self.post(item.thread_id, "tool", item.message_id, subject, call.id)
        return Park(approval.id)


def _is_about(approval: Approval, call: ToolCall) -> bool:
    subject = approval.subject
    return bool(subject["tool"] == call.name and subject["arguments"] == call.arguments)
