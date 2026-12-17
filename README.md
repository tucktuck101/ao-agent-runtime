# Pukumahi

A foundational template for building **always-on AI agents** in Python.

> **The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**

**Status:** M1 in progress. A first Agent answers messages from the CLI.

```bash
PUKUMAHI_PROVIDER=fake uv run pukumahi-agent &   # or set OPENROUTER_API_KEY and drop PUKUMAHI_PROVIDER
uv run pukumahi send "hello"                     # --no-wait prints the Thread ID; --thread ID continues one
```

The Agent's name, system prompt and model live in `agent.yaml` (path: `$PUKUMAHI_AGENT_CONFIG`, default `./agent.yaml`). Edit it while the Agent runs; the next model call uses the new values. An invalid edit is logged and the last good config stays in use. The OpenRouter key stays in the environment.

## Repository layout

```text
agent/            application layer: skills, extensions, prompts (yours)
src/pukumahi/     the harness, data layer and tool runner
docs/             vision and ADRs
.agents/skills/   development skills for coding agents (mattpocock/skills)
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/), `make`.

```bash
make setup   # Python dependencies from uv.lock
make check   # ruff + mypy
make test    # pytest (no network, no real model)
```

The repo includes engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) for Claude Code, Codex and Pi. Issues are tracked on GitHub; see `docs/agents/`.

## Documentation

- [Vision](docs/vision.md): the original brief
- [M1: walking skeleton](docs/milestones/m1-walking-skeleton.md)
- [Glossary](GLOSSARY.md)
- [Decisions](docs/adr/)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
