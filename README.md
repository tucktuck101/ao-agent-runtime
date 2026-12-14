# ao-agent-runtime

A foundational template for building **always-on AI agents** in Python.

> **The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**

Agent harnesses such as [Pi](https://github.com/earendil-works/pi) are built around an interactive conversation. An agent that runs continuously needs more than that: lifecycle and recovery, Triggers and schedules, a Work item queue, persistent state and objectives, human approval that can wait for days, observability and security boundaries. This repo is a Python agent harness with those capabilities built in, not bolted on. It uses Pi as its reference architecture.

**Status:** design done, implementation not started. See the [roadmap](docs/roadmap.md).

## Architecture

| Layer | Provided by | Location |
|---|---|---|
| Application: purpose, instructions, objectives, skills, extensions, tools | You | `agent/` |
| Harness: agent loop, providers, sessions, tools, queue, scheduling, channels, human requests, state, observability | This template | `src/ao_harness/` |

Details: [architecture](docs/architecture.md), [glossary](GLOSSARY.md) and [decisions](docs/adr/).

## Repository layout

```text
agent/            application layer: agent.yaml, skills, extensions, prompts (yours)
src/ao_harness/   the always-on harness
examples/         reference agents
deploy/docker/    container deployment
docs/             vision, architecture, roadmap, ADRs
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
- [Glossary](GLOSSARY.md)
- [Roadmap](docs/roadmap.md)
- [Decisions](docs/adr/)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
