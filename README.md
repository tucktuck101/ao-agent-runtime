# Pukumahi

A foundational template for building **always-on AI agents** in Python.

> **The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**

Agent harnesses such as [Pi](https://github.com/earendil-works/pi) are built around an interactive conversation. An agent that runs continuously needs more than that: lifecycle and recovery, Triggers and schedules, a Work item queue, persistent state and objectives, human approval that can wait for days, observability and security boundaries. This repo is a Python agent harness with those capabilities built in, not bolted on. It uses Pi as its reference architecture.

**Status:** design in progress (M0.5); implementation not started. See the [roadmap](docs/roadmap.md).

## Architecture

| Layer | Provided by | Location |
|---|---|---|
| Application: purpose, instructions, objectives, skills, extensions, tools | You | `agent/` |
| Harness: agent loop, providers, sessions, recovery, scheduling client, human requests, memory, observability | This template | `src/pukumahi.harness/` |
| Tool runner: one offline container per slot, no credentials; the only place tools run | This template | `src/pukumahi.runner/` |
| Platform, one per factory: data service, egress broker (with the delivery module), one Postgres with a database per agent | This template | `src/pukumahi.data/`, `deploy/` |

An orchestrator such as n8n (the tested one in v1) moves work between agents through the Trigger API and receives signed Results. Tools run in Docker on every host, and the only network route out is the credential broker. See [architecture](docs/architecture.md), [glossary](GLOSSARY.md) and [decisions](docs/adr/).

## Repository layout

```text
agent/            application layer: agent.yaml, skills, extensions, prompts (yours)
src/pukumahi.harness/   the always-on harness
src/pukumahi.runner/    the tool-runner supervisor
src/pukumahi.data/      the platform: data service, broker
examples/         reference agents
deploy/docker/    container deployment (agent stacks and the platform)
docs/             vision, architecture, design specs, roadmap, ADRs
GLOSSARY.md       project vocabulary
.agents/skills/   development skills for coding agents (mattpocock/skills)
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/), `make`.

```bash
make setup   # Python dependencies from uv.lock
make check   # ruff + mypy
```

The repo includes engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) for Claude Code, Codex and Pi. Issues are tracked on GitHub; see `docs/agents/`.

## Documentation

- [Vision](docs/vision.md): the original brief (partly superseded; see the note at its top)
- [Architecture](docs/architecture.md): layers, flow and decisions
- Design specs in [docs/design/](docs/design/):
  [execution](docs/design/execution.md) (tool runner, workspace, Work items, recovery),
  [memory](docs/design/memory.md),
  [operations](docs/design/operations.md) (Budgets, migrations, secrets, telemetry),
  [data platform](docs/design/data-platform.md) (topology, backup, erasure),
  [trust and egress](docs/design/trust-and-egress.md),
  [orchestration and operators](docs/design/orchestration-and-operators.md);
  [technical decisions](docs/design/technical-decisions.md) index them by `TD-n`
- [Glossary](GLOSSARY.md)
- [Roadmap](docs/roadmap.md)
- [Decisions](docs/adr/) and the [adversarial review](docs/reviews/rebuttal-ledger.md)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
