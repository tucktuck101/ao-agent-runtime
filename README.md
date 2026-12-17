# Pukumahi

A foundational template for building **always-on AI agents** in Python.

> **The template provides everything that makes an agent always-on. The developer provides everything that makes the agent useful for a particular purpose.**

**Status:** M1 in progress. A first Agent answers messages from the CLI.

```bash
PUKUMAHI_PROVIDER=fake uv run pukumahi-agent &   # or set OPENROUTER_API_KEY and drop PUKUMAHI_PROVIDER
uv run pukumahi send "hello"                     # --no-wait prints the Thread ID; --thread ID continues one
```

The Agent keeps **Memory** as Markdown files in `$PUKUMAHI_MEMORY` (default `~/pukumahi/memory`, outside the workspace): an `index.md` it sees on every turn plus topic files it reads on demand. Say "remember that…" / "forget that…", or use `uv run pukumahi send "/remember <fact>"`, `"/forget <fact>"` and `"/memory"`. You can edit the files too.

Manage **Threads** from the keyboard: in the full-screen CLI (`uv run pukumahi`) press `/` in the Inbox, or type in a Thread, to run `/new`, `/open <thread>`, `/archive`, `/delete` and `/help` (in the Inbox they act on the selected Thread). `uv run pukumahi send "/archive" --thread ID` (also `/delete`, `/open ID`, `/help`) does the same without the full-screen CLI. An archived Thread leaves the Inbox, and comes back when you write in it again (`/open ID` still reaches it). You can also just ask the Agent to archive or delete a Thread.

The Agent's name, system prompt and model live in `agent.yaml` (path: `$PUKUMAHI_AGENT_CONFIG`, default `./agent.yaml`). Edit it while the Agent runs; the next model call uses the new values. An invalid edit is logged and the last good config stays in use. The OpenRouter key stays in the environment.

Every Tool action (`read`, `write` and `bash`, reads included) needs your **Approval** unless a **Permission** in `permissions.yaml` allows it (`$PUKUMAHI_PERMISSIONS`, default `./permissions.yaml`, which is untracked: copy `permissions.example.yaml` there to start; the container's `init-home` does that for you). The template is a safe baseline: reads anywhere in the workspace, writes in `agent/`, and a few exact informational commands (`git status`, `ls`, …); every other action asks. Its comments list rules to avoid and why. Answer an Approval with approve once, always allow (the Agent appends the Permission to the file) or deny (which ends the Run). Edits to the file apply to the next action. Tools cannot read or change it, but `bash` is not sandboxed: a command you approve can edit any file the Agent can write, so read the command before approving.

## Run the Agent (Colima)

The Agent runs in a container, started with `docker compose`, and keeps running with no CLI open.

```bash
colima start                  # once; Colima shares only $HOME with its VM
make container-init           # creates ~/pukumahi/{workspace,memory,config,.env}; edit .env (OPENROUTER_API_KEY)
make container-up             # docker compose up --detach --build --wait
uv run pukumahi send "hello"
make container-down           # stop (state is kept in the `data` volume)
```

| On the Mac | In the container | |
|---|---|---|
| `~/pukumahi/workspace` | `/workspace` | shared with the Agent |
| `~/pukumahi/memory/` | `/memory` | the Agent's Memory: plain Markdown (`index.md` plus topic files) you can read and edit |
| `~/pukumahi/config/` | `/config` | `agent.yaml` and `permissions.yaml`; a directory, not single files, so editors that replace a file on save keep working |
| `~/pukumahi/.env` | environment | `TZ`, `OPENROUTER_API_KEY`, `GITHUB_TOKEN`, ...; never in the image |
| (named volume `data`) | `/data` | SQLite; survives `docker compose restart` |

The API is published on `127.0.0.1:8765` only (`PUKUMAHI_PORT` changes the host port). It has no login, so it refuses what a web page in your browser could send: requests with an `Origin` header, bodies that are not `application/json` (send `-H 'Content-Type: application/json'` with `curl`), and a `Host` other than `localhost`, `127.0.0.1` or `[::1]`. Set `PUKUMAHI_HOME` to use a folder other than `~/pukumahi`. The container runs as root with no sandbox. `make container-smoke` builds and checks all of this with the fake provider on a throwaway project and port (needs Colima; not part of `make test`).

## Repository layout

```text
agent/            application layer: skills, extensions, prompts (yours)
src/pukumahi/     the harness (loop and always-on core), data layer, tool runner, and the API/CLI/TUI around them
docs/             vision and ADRs
.agents/skills/   development skills for coding agents (mattpocock/skills)
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/), `make`.

```bash
make setup   # Python dependencies from uv.lock
make check   # ruff + mypy
make test    # pytest (no network, no real model)
make container-smoke   # container check under Colima (builds the image; not in `make test`)
make e2e               # the milestone's nine scenarios against the container (Colima; scripted model)
```

The repo includes engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) for Claude Code, Codex and Pi. Issues are tracked on GitHub; see `docs/agents/`.

## Documentation

- [Vision](docs/vision.md): the original brief
- [M1: walking skeleton](docs/milestones/m1-walking-skeleton.md)
- [Runbook: the GitHub-issues scenario by hand](docs/runbooks/github-issues-by-hand.md): the real-model, real-repo check
- [Glossary](GLOSSARY.md)
- [Decisions](docs/adr/)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
