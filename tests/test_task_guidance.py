"""Ticket #25: what the model is told about requests with a time or a recurrence.

A real model's choice cannot be tested here, so these check what the Agent sends it (via the
scripted provider): the guidance to create the Task first, and a Task prompt that leaves the
asking to `ask_before_run`. How to judge a real model against it: README, "Choosing a model".
"""

from pukumahi.harness.provider import Context, ToolSpec
from tests.support import AgentHarness, eventually


async def pass_time(harness: AgentHarness, seconds: float) -> None:
    await harness.clock.advance(seconds)
    await harness.agent.scheduler.tick()
    await eventually(lambda: len(harness.provider.calls) >= 1)


async def sent_context(harness: AgentHarness, text: str = "hi") -> Context:
    harness.provider.add("ok")
    await harness.client.send(text)
    return harness.provider.calls[-1][1]


def tool(context: Context, name: str) -> ToolSpec:
    [spec] = [t for t in context.tools if t.name == name]
    return spec


async def test_the_model_is_told_to_create_the_task_first_for_every_kind_of_timing(
    harness: AgentHarness,
) -> None:
    prompt = (await sent_context(harness)).system_prompt

    for phrase, create_tool in [
        ("every hour", "create_schedule"),
        ("daily", "create_schedule"),
        ("in two hours", "create_timer"),
        ("changes", "create_watch"),
    ]:
        assert phrase in prompt, phrase
        assert create_tool in prompt, create_tool
    # ... and that the Run, not this Thread, does the work, so it must not start with bash.
    assert "not to do the work now" in prompt
    assert "bash" in prompt


async def test_the_model_is_told_never_to_choose_a_watch_interval(harness: AgentHarness) -> None:
    context = await sent_context(harness)

    assert "do not pick one" in context.system_prompt
    assert "asked to confirm the interval" in context.system_prompt
    description = tool(context, "create_watch").description
    assert "do NOT guess" in description and "Ask them how often" in description
    assert "confirm the interval" in description
    assert "interval_seconds" not in tool(context, "create_watch").parameters["required"]


async def test_the_guidance_does_not_depend_on_agent_yaml(harness: AgentHarness) -> None:
    harness.write_agent_yaml(system_prompt="You are a pirate.")

    prompt = (await sent_context(harness)).system_prompt

    assert prompt.startswith("You are a pirate.")
    assert "create_schedule" in prompt and "ask_before_run" in prompt


async def test_a_run_gets_the_same_guidance_and_is_told_its_prompt_is_the_work(
    harness: AgentHarness,
) -> None:
    harness.provider.add("done")
    await harness.client.create_timer("check X", in_seconds=60)
    await pass_time(harness, 60)

    [(_, run_context)] = harness.provider.calls

    assert "create_timer" in run_context.system_prompt
    assert "do it" in run_context.system_prompt  # a Run's own prompt is not itself a request


async def test_creating_tools_tell_the_model_to_call_them_first_and_not_do_the_work(
    harness: AgentHarness,
) -> None:
    context = await sent_context(harness)

    for name in ("create_schedule", "create_timer", "create_watch"):
        description = tool(context, name).description
        assert "first" in description and "do not" in description, name


async def test_the_task_prompt_is_told_to_leave_approval_to_ask_before_run(
    harness: AgentHarness,
) -> None:
    context = await sent_context(harness)

    for name in ("create_schedule", "create_timer", "create_watch"):
        spec = tool(context, name)
        prompt_help = spec.parameters["properties"]["prompt"]["description"]
        ask_help = spec.parameters["properties"]["ask_before_run"]["description"]
        assert "approval" in prompt_help and "ask_before_run" in prompt_help, name
        assert "prompt" in ask_help, name
