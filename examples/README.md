# Examples

Reference agents that prove the template meets its [success criteria](../docs/vision.md#success-criteria). None exist yet; planned:

| Example | Demonstrates | Milestone |
|---|---|---|
| `config-only/` | A useful agent built from `agent.yaml`, prompts and skills alone, deployed with `ao deploy` | M8 |
| `custom-logic/` | An agent that adds Python Extensions: tools, schedules and an outbound delivery format | M8 |
| `software-factory/` | Two to three agents (coder, reviewer, security) orchestrated by n8n through correlated Triggers and signed Results, with a Kestra variant. The first version is the M5 slice | M5, packaged in M8 |

Every example runs on the platform: compose files attach an agent stack to the platform networks and tools run in tool-runner containers. Examples must not leak domain concepts into `src/ao_harness/`.
