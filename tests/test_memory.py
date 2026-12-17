"""Ticket #8: the Agent keeps facts across Threads in Markdown Memory, and the person can teach,
correct and inspect it, in plain language or with Slash commands."""

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from pukumahi.client import AgentError
from pukumahi.data.sqlite import SqliteStorage
from pukumahi.data.storage import WorkItem
from pukumahi.harness.agent import Agent
from pukumahi.harness.agent_config import AgentConfig
from pukumahi.harness.clock import ManualClock
from pukumahi.harness.messages import ToolCall, ToolResultMessage
from pukumahi.harness.providers.fake import CallTool, ScriptedProvider
from pukumahi.harness.tools import Block, Decision, Tool
from pukumahi.slash import SlashCommand, SlashError, parse_slash
from tests.support import TOOL_USER, AgentHarness

CAT = "The operator's cat is called Miso."


def system_prompt(harness: AgentHarness, call: int = -1) -> str:
    return harness.provider.calls[call][1].system_prompt


async def results(harness: AgentHarness, thread_id: str) -> list[ToolResultMessage]:
    view = await harness.client.get_thread(thread_id)
    return [m.message for m in view.messages if isinstance(m.message, ToolResultMessage)]


# Plain language: the model calls the Memory Tools


async def test_remember_in_one_thread_is_known_in_a_new_thread(harness: AgentHarness) -> None:
    harness.provider.add(CallTool("remember", {"fact": CAT}), "Noted.", "Her name is Miso.")

    first = await harness.client.send("remember that my cat is called Miso")
    second = await harness.client.send("what is my cat called?")

    assert first.error is None
    assert (harness.memory_dir / "index.md").read_text() == f"- {CAT}\n"
    assert second.thread_id != first.thread_id
    assert CAT not in system_prompt(harness, 0)  # nothing known at the start of Thread one
    assert CAT in system_prompt(harness, 1)  # known mid-Run, once saved
    assert CAT in system_prompt(harness, 2)  # known at the start of a new Thread


async def test_the_index_is_read_at_the_start_of_every_thread_including_hand_edits(
    harness: AgentHarness,
) -> None:
    harness.memory_dir.mkdir()
    (harness.memory_dir / "index.md").write_text("- Written by hand.\n")
    harness.provider.add("a", "b")

    await harness.client.send("hi")
    (harness.memory_dir / "index.md").write_text("- Edited by hand.\n")
    await harness.client.send("hi again")

    assert "Written by hand." in system_prompt(harness, 0)
    assert "Edited by hand." in system_prompt(harness, 1)
    assert "Written by hand." not in system_prompt(harness, 1)
    assert "You are a test agent." in system_prompt(harness, 0)


async def test_forget_removes_the_fact_from_later_threads(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("remember", {"fact": CAT}),
        CallTool("remember", {"fact": "The operator drinks tea."}),
        "Noted.",
        CallTool("forget", {"fact": "cat is called miso"}),
        "Forgotten.",
        "Nothing about a cat.",
    )

    await harness.client.send("remember my cat and my tea")
    forgot = await harness.client.send("forget that my cat is called Miso")
    await harness.client.send("what do you know?")

    assert forgot.error is None
    assert (harness.memory_dir / "index.md").read_text() == "- The operator drinks tea.\n"
    assert "Miso" not in system_prompt(harness)
    assert "drinks tea" in system_prompt(harness)


async def test_memory_tools_need_no_approval(harness: AgentHarness) -> None:
    asked: list[str] = []

    async def deny_everything(item: WorkItem, call: ToolCall, tool: Tool) -> Decision:
        asked.append(call.name)
        return Block("not allowed")

    harness.agent.gate = deny_everything
    harness.provider.add(
        CallTool("remember", {"fact": CAT}),
        CallTool("forget", {"fact": CAT}),
        CallTool("read_memory", {"topic": "nope"}),
        CallTool("write", {"path": "x.txt", "content": "x"}),
        "done",
    )

    result = await harness.client.send("use memory")

    assert result.error is None
    assert asked == ["write"]  # only the file Tool was put to the gate
    memory_results = (await results(harness, result.thread_id))[:2]
    assert [r.text for r in memory_results] == [f"Remembered: {CAT}", f"Forgot: {CAT}"]
    assert not (harness.workspace / "x.txt").exists()


async def test_topic_files_are_listed_in_the_index_and_read_on_demand(
    harness: AgentHarness,
) -> None:
    harness.provider.add(
        CallTool("remember", {"fact": "Project Kiwi ships in March.", "topic": "Work Projects"}),
        CallTool("read_memory", {"topic": "work-projects"}),
        "ok",
        "fresh thread",
    )

    result = await harness.client.send("remember my project's date")
    await harness.client.send("hello")

    topic_file = harness.memory_dir / "work-projects.md"
    assert "- Project Kiwi ships in March." in topic_file.read_text()
    assert "[work-projects](work-projects.md)" in (harness.memory_dir / "index.md").read_text()
    read_result = (await results(harness, result.thread_id))[1]
    assert "Project Kiwi ships in March." in read_result.text
    assert "work-projects.md" in system_prompt(harness)  # a new Thread sees the pointer...
    assert "Kiwi" not in system_prompt(harness)  # ...but not the detail


async def test_forgetting_the_last_fact_of_a_topic_removes_its_file_and_pointer(
    harness: AgentHarness,
) -> None:
    await harness.client.remember("Kiwi ships in March.", topic="work")
    await harness.client.remember("Short fact.")

    await harness.client.forget("kiwi ships")

    assert not (harness.memory_dir / "work.md").exists()
    assert (harness.memory_dir / "index.md").read_text() == "- Short fact.\n"


async def test_a_tool_error_tells_the_model_what_went_wrong(harness: AgentHarness) -> None:
    harness.provider.add(
        CallTool("forget", {"fact": "something never saved"}),
        CallTool("remember", {"fact": "  "}),
        CallTool("read_memory", {"topic": "missing"}),
        "ok",
    )

    result = await harness.client.send("go")

    forgot, empty, read = await results(harness, result.thread_id)
    assert forgot.is_error and "nothing in Memory matches" in forgot.text
    assert empty.is_error and "non-empty" in empty.text
    assert read.is_error and "no such topic" in read.text


# File Tools cannot reach the folder


async def test_file_tools_cannot_reach_the_memory_folder(harness: AgentHarness) -> None:
    await harness.client.remember(CAT)
    index = harness.memory_dir / "index.md"
    harness.workspace.mkdir(exist_ok=True)
    (harness.workspace / "link").symlink_to(harness.memory_dir)
    harness.provider.add(
        CallTool("read", {"path": str(index)}),
        CallTool("read", {"path": "../memory/index.md"}),
        CallTool("read", {"path": "link/index.md"}),
        CallTool("write", {"path": str(index), "content": "- hacked\n"}),
        CallTool("write", {"path": "link/index.md", "content": "- hacked\n"}),
        CallTool("write", {"path": "link/new.md", "content": "x"}),
        "blocked",
    )

    result = await harness.client.send("read and rewrite my memory")

    attempts = await results(harness, result.thread_id)
    assert len(attempts) == 6
    assert all(a.is_error and "outside the workspace" in a.text for a in attempts)
    assert index.read_text() == f"- {CAT}\n"
    assert not (harness.memory_dir / "new.md").exists()


async def test_the_memory_folder_must_not_be_inside_the_workspace(tmp_path: Path) -> None:
    storage = await SqliteStorage.open(tmp_path / "db")
    try:
        with pytest.raises(ValueError, match="outside the workspace"):
            Agent(
                storage=storage,
                provider=ScriptedProvider(),
                clock=ManualClock(),
                workspace=tmp_path / "ws",
                memory_dir=tmp_path / "ws" / "memory",
                config=AgentConfig,
                permissions_path=tmp_path / "permissions.yaml",
                timezone=ZoneInfo("UTC"),
                tool_user=TOOL_USER,
            )
    finally:
        await storage.close()


# Client API


async def test_client_api_remembers_forgets_and_reads_memory(harness: AgentHarness) -> None:
    empty = await harness.client.get_memory()
    assert (empty.index, empty.topics) == ("", {})

    said = await harness.client.remember(CAT)
    await harness.client.remember("Sam is the operator's brother.", topic="family")
    duplicate = await harness.client.remember(CAT.lower().upper())

    view = await harness.client.get_memory()
    assert said == f"Remembered: {CAT}"
    assert duplicate.startswith("Already remembered")
    assert view.index.count(CAT) == 1
    assert "[family](family.md)" in view.index
    assert "Sam is the operator's brother." in view.topics["family"]

    assert await harness.client.forget("miso") == f"Forgot: {CAT}"
    assert CAT not in (await harness.client.get_memory()).index
    assert harness.provider.calls == []  # no model involved


async def test_forget_refuses_when_nothing_or_several_facts_match(harness: AgentHarness) -> None:
    await harness.client.remember("Likes green tea.")
    await harness.client.remember("Likes black coffee.")

    with pytest.raises(AgentError, match="nothing in Memory matches"):
        await harness.client.forget("likes red wine")
    with pytest.raises(AgentError, match="matches 2 facts"):
        await harness.client.forget("likes")
    with pytest.raises(AgentError, match="non-empty"):
        await harness.client.remember("   ")

    assert await harness.client.forget("likes green tea") == "Forgot: Likes green tea."
    assert (harness.memory_dir / "index.md").read_text() == "- Likes black coffee.\n"


async def test_forget_leaves_hand_written_notes_alone(harness: AgentHarness) -> None:
    harness.memory_dir.mkdir()
    index = harness.memory_dir / "index.md"
    index.write_text("# About me\n\nPlain note.\n\n- Likes tea.\n- Likes coffee.\n")

    await harness.client.forget("tea")

    assert index.read_text() == "# About me\n\nPlain note.\n\n- Likes coffee.\n"


async def test_memory_survives_an_agent_restart(harness: AgentHarness) -> None:
    await harness.client.remember(CAT)

    await harness.restart()

    assert CAT in (await harness.client.get_memory()).index


# Slash commands


async def test_remember_slash_command_stores_a_fact_a_new_thread_uses(
    harness: AgentHarness,
) -> None:
    result = await harness.cli("send", f"/remember {CAT}")
    harness.provider.add("Miso!")
    await harness.client.send("what is my cat called?")

    assert (result.code, result.stderr) == (0, "")
    assert result.stdout == f"Remembered: {CAT}\n"
    assert CAT in system_prompt(harness)
    assert len(harness.provider.calls) == 1  # the slash command itself did not call the model


async def test_forget_slash_command_removes_it_and_memory_shows_what_is_left(
    harness: AgentHarness,
) -> None:
    await harness.cli("send", f"/remember {CAT}")
    await harness.cli("send", "/remember Likes tea.")

    forgot = await harness.cli("send", "/forget  cat is called MISO")
    shown = await harness.cli("send", "/memory")

    assert forgot.stdout == f"Forgot: {CAT}\n"
    assert shown.stdout == "- Likes tea.\n"


async def test_memory_slash_command_shows_the_index_and_topic_files(harness: AgentHarness) -> None:
    empty = await harness.cli("send", "/memory")
    await harness.client.remember("Likes tea.")
    await harness.client.remember("Kiwi ships in March.", topic="work")

    shown = await harness.cli("send", "/memory")

    assert empty.stdout == "Memory is empty.\n"
    assert shown.stdout == (
        "- Likes tea.\n- [work](work.md)\n\n--- work.md ---\n# Work\n\n- Kiwi ships in March.\n"
    )


async def test_slash_command_problems_are_reported_without_calling_the_model(
    harness: AgentHarness,
) -> None:
    unknown = await harness.cli("send", "/frobnicate now")
    missing = await harness.cli("send", "/remember")
    extra = await harness.cli("send", "/memory please")
    refused = await harness.cli("send", "/forget something never saved")

    assert (unknown.code, unknown.stderr) == (2, "error: unknown command: /frobnicate\n")
    assert (missing.code, missing.stderr) == (2, "error: usage: /remember <fact>\n")
    assert (extra.code, extra.stderr) == (2, "error: usage: /memory\n")
    assert refused.code == 1
    assert "nothing in Memory matches" in refused.stderr
    assert harness.provider.calls == []


async def test_a_message_that_merely_starts_with_a_slash_is_sent_to_the_agent(
    harness: AgentHarness,
) -> None:
    harness.provider.add("It is a file.")

    result = await harness.cli("send", "/etc/hosts - what is this?")

    assert result.code == 0
    assert result.stdout == "It is a file.\n"


def test_parse_slash() -> None:
    assert parse_slash("hello") is None
    assert parse_slash("/etc/hosts is a file") is None
    assert parse_slash("  /Remember  likes tea \n") == SlashCommand("remember", "likes tea")
    assert parse_slash("/remember line one\nline two") == SlashCommand(
        "remember", "line one\nline two"
    )
    assert parse_slash("/memory") == SlashCommand("memory", "")
    with pytest.raises(SlashError, match="unknown command: /nope"):
        parse_slash("/nope")
    with pytest.raises(SlashError, match=r"usage: /forget <fact>"):
        parse_slash("/forget")
    with pytest.raises(SlashError, match=r"usage: /memory"):
        parse_slash("/memory extra")
