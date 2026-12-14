# AGENTS.md

Guidance for coding agents working **on this repository**. It is not instructions for agents built with it.

## What this repo is

A reusable template for always-on AI agents: a Python agent **Harness** (`src/ao_harness/`) with the always-on capabilities built in. Pi is its reference architecture, not a dependency. Start with `GLOSSARY.md`, `docs/architecture.md` and `docs/adr/`.

## Layout

- `src/ao_harness/`: the Harness. Must stay project-agnostic; no domain concepts. Never imports `ao_data`.
- `src/ao_data/`: the data engine and data service (the Data layer). Talks to Postgres; never calls a model.
- `docs/design/technical-decisions.md`: numbered implementation decisions (`TD-n`); cite them in code and reviews.
- `agent/`: application layer owned by projects created from the template.
- `examples/`, `deploy/docker/`: reference agents and deployment.
- `.agents/skills/` (symlinked in `.claude/skills/`): development skills from mattpocock/skills, tracked in `skills-lock.json`. Update with `npx skills@latest update`; do not hand-edit them unless deliberately forking.

## Commands

- `make setup`: install Python dependencies from `uv.lock`
- `make check`: lint and typecheck
- `make format`: apply ruff fixes and formatting

## Rules

- Before designing a Harness component, check how [Pi](https://github.com/earendil-works/pi) solves it, then design for always-on operation. Borrow ideas, not code; copied code needs its MIT notice in `THIRD_PARTY_NOTICES.md`.
- Use the vocabulary in `GLOSSARY.md`.
- Test-first with pytest and the faux provider; no real LLM calls in tests.
- Record hard-to-reverse, non-obvious trade-offs as ADRs in `docs/adr/` (format: `.agents/skills/domain-modeling/ADR-FORMAT.md`).

## Agent skills

### Issue tracker

GitHub Issues on tucktuck101/ao-agent-runtime, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` (created lazily) and `docs/adr/`. See `docs/agents/domain.md`.
