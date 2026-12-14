# AGENTS.md

Guidance for coding agents working **on this repository**. It is not instructions for agents built with it.

## What this repo is

A reusable template for always-on AI agents. A Python runtime (`src/ao_runtime/`) drives the upstream Pi coding agent harness (`pi/`) over Pi's RPC protocol. Start with `docs/vision.md`, `docs/architecture.md` and `docs/adr/`.

## Layout

- `src/ao_runtime/`: always-on runtime. Must stay project-agnostic; no domain concepts.
- `pi/`: pinned Pi harness (npm). Change the version only deliberately.
- `agent/`: application layer owned by projects created from the template.
- `examples/`, `deploy/docker/`: reference agents and deployment.
- `.agents/skills/` (symlinked in `.claude/skills/`): development skills from mattpocock/skills, tracked in `skills-lock.json`. Update with `npx skills@latest update`; do not hand-edit them unless deliberately forking.

## Commands

- `make setup`: install Python (uv) and Pi (npm) dependencies from lockfiles
- `make check`: lint, typecheck, confirm Pi is runnable
- `make format`: apply ruff fixes and formatting

## Rules

- Pi native first: use RPC commands, Pi settings, extensions, skills or MCP before building it in Python.
- Depend on the documented Pi RPC protocol only, not on Pi internals.
- Deterministic operational logic stays in Python; reasoning stays in Pi.
- Record hard-to-reverse, non-obvious trade-offs as ADRs in `docs/adr/` (format: `.agents/skills/domain-modeling/ADR-FORMAT.md`).

## Agent skills

### Issue tracker

GitHub Issues on tucktuck101/ao-agent-runtime, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` (created lazily) and `docs/adr/`. See `docs/agents/domain.md`.
