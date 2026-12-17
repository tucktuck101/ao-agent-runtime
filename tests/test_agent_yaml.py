"""Live reload of agent.yaml: edits apply to the next model call; bad edits are rejected."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from pukumahi.config import Settings
from pukumahi.harness.agent_config import AgentConfig, AgentConfigFile, ConfigError
from tests.support import AgentHarness, configured_prompt

REPO_ROOT = Path(__file__).resolve().parent.parent


async def ask(harness: AgentHarness, text: str = "hi") -> tuple[str, str]:
    """Send one message; return the (model, system prompt) the provider was called with."""
    harness.provider.add("ok")
    await harness.client.send(text)
    model, context = harness.provider.calls[-1]
    return model, configured_prompt(context.system_prompt)


async def test_editing_the_system_prompt_changes_the_next_model_call(
    harness: AgentHarness,
) -> None:
    assert await ask(harness) == ("m1", "You are a test agent.")

    harness.write_agent_yaml(system_prompt="You are a pirate.")

    assert await ask(harness) == ("m1", "You are a pirate.")


async def test_editing_the_model_switches_the_model_for_the_next_call(
    harness: AgentHarness,
) -> None:
    harness.write_agent_yaml(model="anthropic/claude-sonnet")

    assert await ask(harness) == ("anthropic/claude-sonnet", "You are a test agent.")


async def test_edit_applies_to_a_thread_already_in_progress(harness: AgentHarness) -> None:
    harness.provider.add("one", "two")
    first = await harness.client.send("hi")
    harness.write_agent_yaml(system_prompt="Now terse.")
    await harness.client.send("again", first.thread_id)

    prompts = [configured_prompt(context.system_prompt) for _, context in harness.provider.calls]
    assert prompts == ["You are a test agent.", "Now terse."]


async def test_edit_made_by_replacing_the_file_applies(harness: AgentHarness) -> None:
    """Editors save by writing a new file and renaming it over the old one (new inode)."""
    old_inode = harness.agent_yaml.stat().st_ino
    replacement = harness.agent_yaml.with_name("agent.yaml.swp")
    replacement.write_text("model: replaced\nsystem_prompt: Replaced prompt.\n")
    os.replace(replacement, harness.agent_yaml)
    assert harness.agent_yaml.stat().st_ino != old_inode

    assert await ask(harness) == ("replaced", "Replaced prompt.")


async def test_invalid_edit_is_rejected_with_a_clear_error_and_last_good_config_stays(
    harness: AgentHarness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.write_agent_yaml(system_prompt="Good edit.")
    assert await ask(harness) == ("m1", "Good edit.")

    with caplog.at_level(logging.WARNING, logger="pukumahi.harness.reloading"):
        harness.agent_yaml.write_text("model: [unclosed\n")
        assert await ask(harness) == ("m1", "Good edit.")
        harness.agent_yaml.write_text("model: m2\nsystem_promt: typo\n")
        assert await ask(harness) == ("m1", "Good edit.")

    messages = [r.getMessage() for r in caplog.records]
    assert any("agent.yaml" in m and "not valid YAML" in m for m in messages), messages
    assert any("system_promt" in m and "rejected" in m for m in messages), messages

    harness.write_agent_yaml(model="m2", system_prompt="Fixed.")
    assert await ask(harness) == ("m2", "Fixed.")


async def test_a_rejected_file_is_reported_once_not_on_every_call(
    harness: AgentHarness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.agent_yaml.write_text("model: 5\n")
    with caplog.at_level(logging.WARNING, logger="pukumahi.harness.reloading"):
        await ask(harness)
        await ask(harness)
        await ask(harness)

    assert len(caplog.records) == 1


async def test_deleted_file_keeps_the_last_good_config(
    harness: AgentHarness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.agent_yaml.unlink()

    with caplog.at_level(logging.WARNING, logger="pukumahi.harness.reloading"):
        assert await ask(harness) == ("m1", "You are a test agent.")

    assert any("agent.yaml" in r.getMessage() for r in caplog.records)


async def test_restart_with_an_invalid_file_fails_with_a_clear_error(
    harness: AgentHarness,
) -> None:
    await harness.stop()
    harness.agent_yaml.write_text("name: 42\n")

    with pytest.raises(ConfigError, match=r"agent\.yaml.*name.*string"):
        await harness.start()


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("- just\n- a list\n", "mapping"),
        ("", "file is empty"),
        ("model: [a\n", "not valid YAML"),
        ("modle: x\n", "unknown key 'modle'"),
        ("name: ''\n", "'name' must be a non-empty string"),
        ("system_prompt: 3\n", "'system_prompt' must be a non-empty string"),
        ("model:\n", "'model' must be a non-empty string"),
    ],
)
def test_invalid_files_are_rejected_naming_the_problem(
    tmp_path: Path, text: str, complaint: str
) -> None:
    path = tmp_path / "agent.yaml"
    path.write_text(text)

    with pytest.raises(ConfigError, match=complaint):
        AgentConfigFile.load(path)


def test_missing_keys_fall_back_to_defaults(tmp_path: Path) -> None:
    path = tmp_path / "agent.yaml"
    path.write_text("model: only-the-model\n")

    assert AgentConfigFile.load(path)() == AgentConfig(model="only-the-model")


async def test_an_empty_read_is_treated_as_a_partial_write_and_ignored(
    harness: AgentHarness,
) -> None:
    harness.agent_yaml.write_text("")
    assert await ask(harness) == ("m1", "You are a test agent.")

    harness.write_agent_yaml(model="m3")
    assert await ask(harness) == ("m3", "You are a test agent.")


def test_the_shipped_example_is_valid() -> None:
    config = AgentConfigFile.load(REPO_ROOT / "agent.yaml")()

    assert config.name == "Pukumahi"
    assert config.system_prompt.startswith("You are Pukumahi")
    assert config.model


def test_the_config_file_path_is_configurable_and_credentials_stay_in_env() -> None:
    default = Settings.from_env({})
    custom = Settings.from_env(
        {"PUKUMAHI_AGENT_CONFIG": "/config/agent.yaml", "OPENROUTER_API_KEY": "sk-x"}
    )

    assert default.agent_config_path == Path("agent.yaml")
    assert custom.agent_config_path == Path("/config/agent.yaml")
    assert custom.openrouter_api_key == "sk-x"
