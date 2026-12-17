# AGENTS.md

Guidance for coding agents working **on this repository**. It is not instructions for agents built with it.

## What this repo is

A reusable template for always-on AI agents: a Python agent **Harness** (`src/pukumahi.harness/`) with the always-on capabilities built in. Pi is its reference architecture, not a dependency. Start with `GLOSSARY.md`, `docs/architecture.md` and `docs/adr/`; the detailed designs are the six specs in `docs/design/`, indexed by `docs/design/technical-decisions.md`. Where a doc and a spec differ, the spec wins; report it.

## Layout

- `src/pukumahi.harness/`: the Harness. Must stay project-agnostic; no domain concepts. Never imports `pukumahi.data`. Holds no effect credentials.
- `src/pukumahi.runner/`: the tool-runner supervisor. Contains no `pukumahi.harness` code and no secrets.
- `src/pukumahi.data/`: the platform. The data service talks to Postgres and never calls a model; the egress broker (with its delivery module) is a separate subpackage that holds no database credentials and never imports the database code.
- `docs/design/`: the six specs (execution, memory, operations, data-platform, trust-and-egress, orchestration-and-operators) and `technical-decisions.md`, the numbered implementation decisions (`TD-n`); cite them in code and reviews.
- `agent/`: application layer owned by projects created from the template.
- `examples/`, `deploy/docker/`: reference agents and deployment. A deployed agent repository starts no Postgres or data service; it attaches to the platform.
- `.agents/skills/` (symlinked in `.claude/skills/`): development skills from mattpocock/skills, tracked in `skills-lock.json`. Update with `npx skills@latest update`; do not hand-edit them unless deliberately forking.

## Commands

- `make setup`: install Python dependencies from `uv.lock`
- `make check`: lint and typecheck
- `make format`: apply ruff fixes and formatting

## Rules

- Before designing a Harness component, check how [Pi](https://github.com/earendil-works/pi) solves it, then design for always-on operation. Borrow ideas, not code; copied code needs its MIT notice in `THIRD_PARTY_NOTICES.md`.
- Use the vocabulary in `GLOSSARY.md`.
- Tools run only in tool-runner containers, on every host; no code path runs tool subprocesses in the Harness. Never put an effect credential, approval or signing key in the Harness or the runner. The Harness holds only its own model-provider key and its data-service token.
- Operator-owned files (`grants.yaml`, `egress.yaml`, tool declarations) are never written by the agent or read for secrets by the Harness.
- Test-first with pytest and the faux provider; no real LLM calls in tests.
- Record hard-to-reverse, non-obvious trade-offs as ADRs in `docs/adr/` (format: `.agents/skills/domain-modeling/ADR-FORMAT.md`).

## Agent skills

### Issue tracker

GitHub Issues on tucktuck101/pukumahi, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` (created lazily) and `docs/adr/`. See `docs/agents/domain.md`.
