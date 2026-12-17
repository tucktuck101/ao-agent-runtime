# AGENTS.md

Guidance for coding agents working **on this repository**. It is not instructions for agents built with it.

## What this repo is

Pukumahi: a Python template for always-on AI agents. Pi is its reference architecture, not a dependency. The original brief is `docs/vision.md`; decisions are in `docs/adr/`.

## Layout

- `src/pukumahi/harness/`: the agent harness: the agent loop, Tools and providers, and the always-on core (ADR-0003): the `Agent` and its worker, Scheduler and Watches, Approvals and Permissions, Messages out, events. Must stay project-agnostic (nothing about what a particular agent is for). It depends on the `data` Storage protocol and `runner` tools, never on the surface below.
- `src/pukumahi/data/`: the data layer.
- `src/pukumahi/runner/`: the tool runner: every Tool the model can call (workspace, Memory, Task and Thread tools).
- `src/pukumahi/` (outside `harness/`): the surface over the Agent: `api.py` (HTTP server) and `peers.py` (who opened a connection to it), `client.py`, `cli.py`, `slash.py`, `tui/`, `serve.py` and `config.py` (process wiring). They may import `harness/`; it never imports them.
- `agent/`: application layer owned by projects created from the template.
- `.agents/skills/` (symlinked in `.claude/skills/`): development skills from mattpocock/skills, tracked in `skills-lock.json`. Update with `npx skills@latest update`; do not hand-edit them unless deliberately forking.

## Commands

- `make setup`: install Python dependencies from `uv.lock`
- `make check`: lint and typecheck
- `make test`: run the test suite
- `make e2e`: the milestone's "Done when" scenarios against the container on Colima (slow; not in `make test`)
- `make format`: apply ruff fixes and formatting

## Rules

- Before designing a Harness component, check how [Pi](https://github.com/earendil-works/pi) solves it. Borrow ideas, not code; copied code needs its MIT notice in `THIRD_PARTY_NOTICES.md`.
- Test-first with pytest; no real LLM calls in tests.
- Record hard-to-reverse, non-obvious trade-offs as ADRs in `docs/adr/` (format: `.agents/skills/domain-modeling/ADR-FORMAT.md`).

## Agent skills

### Issue tracker

GitHub Issues on tucktuck101/pukumahi, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` (created lazily) and `docs/adr/`. See `docs/agents/domain.md`.
