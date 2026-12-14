# Application layer

Everything that makes **your** agent useful lives here. The runtime (`src/ao_runtime/`) and the Pi harness (`pi/`) are shared foundations; this directory is the part each project owns.

| Path | Contents | Consumed by |
|---|---|---|
| `agent.yaml` | Agent definition: identity, model, objectives, triggers, schedules, permissions | Runtime (`ao_runtime.config`) — schema not yet defined |
| `skills/` | [Pi skills](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md) (`SKILL.md` directories) | Pi |
| `extensions/` | [Pi extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md) (TypeScript) | Pi |
| `prompts/` | [Pi prompt templates](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/prompt-templates.md) | Pi |

Python application logic (event handlers, integrations, custom channels) will plug in through `ao_runtime.extensions`; that contract is an open decision, see [docs/architecture.md](../docs/architecture.md#open-decisions).

Starting a new project from the template should mean editing this directory, not the runtime.
