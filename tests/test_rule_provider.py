"""The rule-script provider the container's `PUKUMAHI_FAKE_SCRIPT` mode uses for end-to-end runs:
a JSON file of rules, reread on every model call, so a test (or the container's mounted config
directory) can change what the "model" does while the Agent runs."""

import json
from pathlib import Path

from pukumahi.harness.messages import (
    AssistantMessage,
    Message,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from pukumahi.harness.provider import Context, Done, TextDelta
from pukumahi.harness.providers.fake import RuleProvider


async def say(
    provider: RuleProvider, *messages: Message, system_prompt: str = "You are a test agent."
) -> AssistantMessage:
    context = Context(system_prompt=system_prompt, messages=messages)
    events = [event async for event in provider.stream("m1", context)]
    done = events[-1]
    assert isinstance(done, Done)
    assert all(isinstance(e, TextDelta) for e in events[:-1])
    return done.message


def write_script(path: Path, rules: list[dict[str, object]]) -> None:
    path.write_text(json.dumps(rules))


async def test_without_a_matching_rule_the_provider_echoes_the_person(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    write_script(script, [{"user": "weather", "reply": "sunny"}])

    reply = await say(RuleProvider(script), UserMessage("hello"))

    assert reply.text == "fake reply to: hello"


async def test_a_missing_script_file_means_no_rules(tmp_path: Path) -> None:
    reply = await say(RuleProvider(tmp_path / "absent.json"), UserMessage("hello"))

    assert reply.text == "fake reply to: hello"


async def test_a_rule_replies_when_the_latest_person_message_matches(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    write_script(script, [{"user": "weath?er", "reply": "sunny"}])

    reply = await say(
        RuleProvider(script), UserMessage("something else"), UserMessage("how is the weather")
    )

    assert reply.text == "sunny"
    assert reply.stop_reason == "stop"


async def test_a_rule_asks_for_a_tool_call_then_replies_with_its_result(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    write_script(
        script,
        [
            {"user": "count", "after": 0, "call": {"name": "bash", "arguments": {"command": "ls"}}},
            {"user": "count", "after": 1, "reply": "it said: {result}"},
        ],
    )
    provider = RuleProvider(script)

    asked = await say(provider, UserMessage("count the files"))
    [call] = asked.tool_calls
    assert (call.name, call.arguments, asked.stop_reason) == ("bash", {"command": "ls"}, "tool_use")

    answered = await say(
        provider,
        UserMessage("count the files"),
        asked,
        ToolResultMessage(call.id, "bash", "a.txt b.txt"),
    )
    assert answered.text == "it said: a.txt b.txt"


async def test_tool_call_ids_do_not_repeat_across_providers(tmp_path: Path) -> None:
    """A restarted Agent builds a new provider; its calls must not reuse a stored call's id."""
    script = tmp_path / "script.json"
    write_script(script, [{"call": {"name": "bash", "arguments": {"command": "ls"}}}])

    first = (await say(RuleProvider(script), UserMessage("go"))).tool_calls[0]
    second = (await say(RuleProvider(script), UserMessage("go"))).tool_calls[0]

    assert isinstance(first, ToolCall)
    assert first.id != second.id


async def test_a_rule_can_match_what_the_model_was_told_in_the_system_prompt(
    tmp_path: Path,
) -> None:
    script = tmp_path / "script.json"
    write_script(script, [{"system": "colour is teal", "user": "colour", "reply": "teal"}])
    provider = RuleProvider(script)

    told = await say(
        provider,
        UserMessage("what colour?"),
        system_prompt="Memory:\n- The favourite colour is teal",
    )
    not_told = await say(provider, UserMessage("what colour?"))

    assert (told.text, not_told.text) == ("teal", "fake reply to: what colour?")


async def test_a_failing_rule_ends_the_reply_with_a_model_error(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    write_script(script, [{"user": "break", "fail": "quota exceeded"}])

    reply = await say(RuleProvider(script), UserMessage("please break"))

    assert (reply.stop_reason, reply.error) == ("error", "quota exceeded")


async def test_edits_to_the_script_apply_to_the_next_call(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    write_script(script, [{"user": "x", "fail": "down"}])
    provider = RuleProvider(script)
    assert (await say(provider, UserMessage("x"))).stop_reason == "error"

    write_script(script, [{"user": "x", "reply": "back up"}])

    assert (await say(provider, UserMessage("x"))).text == "back up"


async def test_an_unreadable_script_is_a_model_error_not_a_crash(tmp_path: Path) -> None:
    script = tmp_path / "script.json"
    script.write_text("{not json")

    reply = await say(RuleProvider(script), UserMessage("hello"))

    assert reply.stop_reason == "error"
    assert reply.error is not None
    assert "script.json" in reply.error
