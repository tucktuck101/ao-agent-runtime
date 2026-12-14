# Application layer

Everything that makes **your** agent useful lives here. The Harness (`src/ao_harness/`) is the shared foundation; this directory is the part each project owns.

| Path | Contents |
|---|---|
| `agent.yaml` | Agent definition: model, instructions, objectives, schedules, tools, channels. Starting shape in [architecture.md](../docs/architecture.md#agentyaml-starting-shape) |
| `prompts/` | Instructions (system prompt) and prompt files |
| `skills/` | Skills (`SKILL.md` directories, in the same format as Pi and Agent Skills) |
| `extensions/` | Python Extensions: modules exposing `setup(agent)` that register tools, hooks, Triggers, schedules and Channels |

Starting a new project from the template should mean editing this directory, not the Harness.
