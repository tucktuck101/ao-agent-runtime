# ao-agent-runtime

A foundational template for building **always-on AI agents** on the [Pi coding agent](https://github.com/earendil-works/pi) harness.

> **The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**

Pi already handles reasoning, tool execution, context and sessions. Running an agent *continuously* needs more: lifecycle management, events and schedules, persistent state and objectives, human-in-the-loop, observability and security boundaries. This repo provides that runtime layer once, so each new agent project only adds its own purpose.

**Status:** early. Repository foundations are in place; the runtime is not implemented yet. See the [roadmap](docs/roadmap.md).

## Architecture

| Layer | Provided by | Location |
|---|---|---|
| Application: objectives, domain logic, skills, integrations | You | `agent/` |
| Always-on runtime: lifecycle, config, events, scheduling, state, communication, observability | This template (Python) | `src/ao_runtime/` |
| Agent harness: reasoning, models, context, sessions, tools, extensions | [Pi](https://github.com/earendil-works/pi), pinned | `pi/` |

The Python runtime controls Pi as a child process over Pi's JSONL RPC protocol. Details: [architecture](docs/architecture.md) and [ADR-0001](docs/adr/0001-python-runtime-driving-pi-over-rpc.md).

## Repository layout

```text
agent/            application layer: agent.yaml, skills, extensions, prompts (yours)
src/ao_runtime/   always-on runtime package
pi/               pinned Pi harness (npm)
examples/         reference agents
deploy/docker/    container deployment
docs/             vision, architecture, roadmap, ADRs
.agents/skills/   development skills for coding agents (mattpocock/skills)
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/), Node.js ≥ 22.19, `make`.

```bash
make setup   # Python deps (uv) + Pi harness (npm), from lockfiles
make check   # ruff, mypy, Pi harness smoke check
```

### Coding-agent skills

The repo includes engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) for Claude Code, Codex and Pi. Run `/setup-matt-pocock-skills` once after the GitHub remote exists, to configure the issue tracker and domain docs.

## Using it for a new agent

Create a repository from this template, then work in `agent/`. See [ADR-0002](docs/adr/0002-github-template-repository.md).

## Documentation

- [Vision](docs/vision.md): goals, principles, success criteria
- [Architecture](docs/architecture.md): layers, process model, capability ownership, open decisions
- [Roadmap](docs/roadmap.md)
- [Decisions](docs/adr/)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
