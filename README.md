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

Every Tool action (`read`, `write` and `bash`, reads included) needs your **Approval** unless a **Permission** in `permissions.yaml` allows it (`$PUKUMAHI_PERMISSIONS`, default `./permissions.yaml`, which is untracked: copy `permissions.example.yaml` there to start; the container's `init-home` does that for you). The template is a safe baseline: reads anywhere in the workspace, writes in `agent/`, a few exact informational commands (`ls`, `date`, …) and `git status`, `git log` and `git diff --stat` with any harmless arguments; every other action asks. Its comments list rules to avoid and why. A `bash` rule with a `*` or `?` also has to pass a per-program check of the arguments (`git log *` never allows `git log --output=f`, `find *` never `-exec`; the programs and options it covers are listed in `src/pukumahi/harness/safe_commands.py`, the reasons in [ADR-0008](docs/adr/0008-wildcard-bash-rules-check-the-arguments.md)); an exact rule (no `*` or `?`) allows exactly its command. *Always allow* (`a`) writes the exact command; for a `git` or `gh` read command an Approval can also offer *always allow the pattern* (`p`): the program and subcommand followed by `*` (`gh issue list *`), shown before you choose and offered only when that rule passes the argument check for the command and the command has no pipe, redirect or chaining ([ADR-0010](docs/adr/0010-always-allow-can-write-a-subcommand-pattern.md)). In a `read` or `write` pattern, `*`, `?` and `**` never match a name that starts with `.` (`.env`, `.git/`, `src/.cache/`): the pattern has to write the dot (`.github/**`, `.*`), so `write: "**"` and `read: "**"` leave dot-files and dot-folders alone. A **write** to a protected path (such as `.git/`, `.vscode/`, `.envrc` or `package.json`; the list is in `src/pukumahi/harness/protected_paths.py`) always asks, whatever the rules say, and never offers *always allow*: those files make code run on your Mac later. Names match case-insensitively and through links (the workspace is a case-insensitive Mac folder), so `.GIT/config`, or a link to `.git`, asks too. Reads of those paths follow your rules like any other path. A rule written before this that relied on `*` or `**` to reach a dot-name, or that allows a protected write, stops applying: name the path in a `read` rule, or approve the write once. Answer an Approval with approve once, always allow (the Agent appends the Permission to the file) or deny (which ends the Run). Edits to the file apply to the next action. Tools cannot read or change it: in the container `bash` runs as an unprivileged user (see below), so even a command you approve cannot edit it. Outside the container, with the Agent running as you, `bash` is not sandboxed: a command you approve can edit any file you can, so read the command before approving.

## Choosing a model

The shipped `agent.yaml` names `openai/gpt-4o-mini`; whether another OpenRouter model handles a request with a time in it is not known until you try it, and no model has been evaluated yet. To evaluate one (it needs `OPENROUTER_API_KEY` and a credit limit on that key; it is not part of `make test`):

1. Set `model:` in `agent.yaml` to the OpenRouter id (it must support tool calling).
2. Send, as separate fresh Threads, `uv run pukumahi send "<request>"` for: the milestone sentence from the [runbook](docs/runbooks/github-issues-by-hand.md) (step 5, "... every hour, ask for approval before each run"), "every weekday at 8 tell me the date", "in two hours remind me to stretch", and "tell me when notes/ changes" (the model must ask how often; whatever interval it then uses, `create_watch` asks you to approve it before the Watch exists, see [ADR-0012](docs/adr/0012-the-person-confirms-the-interval-of-a-watch-the-model-creates.md)).
3. Pass when the first Tool call is `create_schedule`, `create_timer` or `create_watch` (no `bash` or other exploring first), and `/list` shows the Task with `asks first` where approval was asked for. Open the stored prompt in `/list`: it must say what to do and not ask for approval (`ask_before_run` does that).
4. Record the model id, the date and pass or fail per request in the pull request or the issue that changed the model; keep `agent.yaml` as shipped unless a model passes all four.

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
| `~/pukumahi/memory/` | `/srv/pukumahi/memory` | the Agent's Memory: plain Markdown (`index.md` plus topic files) you can read and edit |
| `~/pukumahi/config/` | `/srv/pukumahi/config` | `agent.yaml` and `permissions.yaml`; a directory, not single files, so editors that replace a file on save keep working |
| `~/pukumahi/.env` | environment | `TZ`, `OPENROUTER_API_KEY`, `GITHUB_TOKEN`, ...; never in the image |
| (named volume `data`) | `/srv/pukumahi/data` | SQLite; survives `docker compose restart` |

The API is published on `127.0.0.1:8765` only (`PUKUMAHI_PORT` changes the host port). It has no login, so it refuses what a web page in your browser could send: requests with an `Origin` header, bodies that are not `application/json` (send `-H 'Content-Type: application/json'` with `curl`), and a `Host` other than `localhost`, `127.0.0.1` or `[::1]`. Set `PUKUMAHI_HOME` to use a folder other than `~/pukumahi`. `make container-smoke` builds and checks all of this with the fake provider on a throwaway project and port (needs Colima; not part of `make test`). `make e2e` also runs the Tool-user checks through the Agent's `bash` Tool.

### What `bash` can touch

The Agent process runs as root: it writes `permissions.yaml`, Memory and the database. The commands the `bash` Tool runs do not. They run as the unprivileged Tool user `tool` (uid and gid `10001`; `PUKUMAHI_TOOL_UID`, `PUKUMAHI_TOOL_GID` and `PUKUMAHI_TOOL_HOME` change them; it is only applied when the Agent is root, so **a local run (`pukumahi-agent` as yourself) keeps your own identity and has none of the protection below**: commands can read and write whatever you can, `cat ../.env` included, and use the API). In the container a command can write `/workspace` and its own scratch folders, and nothing else the Agent relies on:

- It cannot read the Agent's environment under `/proc/<pid>/environ` (Linux lets only the same user or root), so `OPENROUTER_API_KEY` is out of reach (it is also removed from the command's environment).
- `/srv/pukumahi` (config, Memory and the database) can only be entered by root. A bind mount on Colima ignores file permissions inside the container (everything shows as `root`, and the Mac decides what may be written), so root-owned files alone would not stop a command from editing `permissions.yaml`; hiding the folders does.
- It cannot use the Agent's API (answer an Approval, add a Task, write Memory): the Agent refuses connections opened by the Tool user's account, including from a process a command left running. Your CLI and TUI are unaffected.
- The Agent's `read` and `write` Tools do not follow a symbolic link a command puts in place after the path was checked.
- The image is read-only; the Tool user's home, `/tmp`, `/var/tmp` and `/dev/shm` are emptied on every start, so nothing a command leaves there survives `docker compose restart`.
- git runs none of the programs a repository's config names for `git status` (`core.fsmonitor`), `git commit` (`core.hooksPath`), `git log --format=%GS` (`gpg.program`) or for a changed file's content filter (`filter.<name>.clean`, `.process`): the commands' environment sets those settings to nothing or `false` through `GIT_CONFIG_COUNT`, which outranks every config file (a clone or a command that edited `.git/config` cannot use them; [ADR-0008](docs/adr/0008-wildcard-bash-rules-check-the-arguments.md)). The filters have names of the repository's own, so the `git` a command finds first on its `PATH` asks the real git, at each call, which filters the repositories that call reads name, and blanks them ([ADR-0009](docs/adr/0009-a-git-ahead-on-path-blanks-the-content-filters-each-call-reads.md)): the repository git finds from where the call starts (also one in a folder below the workspace, in a dot-folder, inside another repository's `.git`, or one a link leads to), every checked-out submodule of it (a nested or embedded repository too, and one a link was put in place of), and a config the same command wrote just before. `git diff` shows a changed submodule as one `Subproject commit` line (`diff.submodule=short`) instead of running `git diff` inside it. A call of git that cannot be asked (git takes more than 10 seconds, fails in a repository it would look inside, or more than 64 repositories are reachable) does not run and says why; other commands are not affected, and every call of git costs about 20 ms. This covers a git found by name: a command that runs `/usr/bin/git` itself, or a script that does, is outside it (a wildcard rule never matches one). `git diff` and `git show` can still run a repository's per-file diff programs (`diff.<name>.command`, `.textconv`), so a wildcard rule only allows them with `--stat`, `--name-only`, ... or `--no-ext-diff --no-textconv`.
- The `write` Tool refuses a file that has more than one hard link, so a link a command made to `.git/config` cannot be written through.
- Setuid escalation is off (`no-new-privileges`), and stopping the Agent still kills a command's whole process group.

Commands still have the network and everything else in the container's environment, notably `GITHUB_TOKEN`/`GH_TOKEN`, which `gh` needs. Create a **fine-grained, read-only token** for it (repository permissions: Metadata read, plus Issues/Pull requests/Contents read only on the repositories the Agent needs; no write access, no other repositories) and set an expiry: anything a command can run can use that token.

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

`make e2e` starts the Agent with `PUKUMAHI_FAST_FORWARD=1`: the scenarios move its clock ahead (`client.advance_clock(seconds)`, `POST /clock/advance`) instead of waiting for cron firings and retry backoff. The Agent refuses that switch unless `PUKUMAHI_PROVIDER=fake` (ADR 0011), and the shipped compose file and `.env.example` never set it. `PUKUMAHI_E2E_NAME` and `PUKUMAHI_E2E_PORT` let two checkouts run `make e2e` side by side.

The repo includes engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) for Claude Code, Codex and Pi. Issues are tracked on GitHub; see `docs/agents/`.

## Documentation

- [Vision](docs/vision.md): the original brief
- [M1: walking skeleton](docs/milestones/m1-walking-skeleton.md)
- [Runbook: the GitHub-issues scenario by hand](docs/runbooks/github-issues-by-hand.md): the real-model, real-repo check
- [Glossary](GLOSSARY.md)
- [Decisions](docs/adr/)

## License

[MIT](LICENSE). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
