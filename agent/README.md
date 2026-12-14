# Application layer

Everything that makes **your** agent useful lives here. The Harness (`src/ao_harness/`) is the shared foundation; this directory is the part each project owns.

| Path | Contents |
|---|---|
| `agent.yaml` | Agent definition: model, instructions, objectives, schedules, budgets, workspace areas, tools, result fields, telemetry. Starting shape in [architecture.md](../docs/architecture.md#agentyaml-starting-shape) |
| `grants.yaml` | Operator-owned: what the agent may reach in the platform, principals and relays. The agent cannot write it |
| `egress.yaml` | Operator-owned: hosts, credential records and the agent's destination allowlist ([trust-and-egress.md](../docs/design/trust-and-egress.md)) |
| `prompts/` | Instructions (system prompt) and prompt files |
| `skills/` | Skills (`SKILL.md` directories, in the same format as Pi and Agent Skills) |
| `extensions/` | Python Extensions: modules exposing `setup(agent)` that register tools, hooks, schedules and outbound delivery formats. They run in the Harness, with no network route except the broker's. Inbound Channels are not Extensions: webhook adapters run in the platform's ingress gateway, and other sources are connector containers that use the Trigger API |
| `migrations/` | Removed: server-side Application code is not supported. Use the per-agent document store (collections declared in `agent.yaml`, created by an operator in `grants.yaml`) |

`ao deploy` validates these files and registers the agent with the platform. Starting a new project from the template should mean editing this directory, not the Harness.
