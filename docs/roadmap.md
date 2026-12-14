# Roadmap

Milestones build outward from the Pi harness. Each one ends with something runnable and tested.

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, pinned Pi harness, docs and ADRs |
| 1 | **Basic Pi harness** | `ao_runtime.harness` starts `pi --mode rpc` with explicit, isolated options. It frames JSONL, correlates commands with responses, streams events, runs prompt-and-wait through `agent_settled`, shuts down cleanly and detects child crashes. A minimal CLI sends one prompt and prints the reply |
| 2 | Lifecycle and state | Long-running process, suspend/resume, signal handling, Pi child supervision and restart, state on a volume |
| 3 | Configuration | `agent.yaml` schema, validation, translation into Pi launch options |
| 4 | Events, schedules, interruption | Event bus, schedules, work queue with steer/follow-up/abort |
| 5 | Communication and human-in-the-loop | First channel; extension UI requests routed to humans |
| 6 | Objectives and memory | Persistent objectives; memory strategies |
| 7 | Observability and security | Logs, health, metrics; permission policy |
| 8 | Docker and examples | Image, compose file, `config-only` and `custom-logic` examples |

Order after milestone 1 is provisional. Open decisions are listed in [architecture.md](architecture.md#open-decisions).
