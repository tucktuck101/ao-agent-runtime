# Runbook: the GitHub-issues scenario, by hand

M1 "Done when" 4 and 5 against the real thing: a real model (OpenRouter) and the real
`tucktuck101/pukumahi` repository. `make e2e` covers the same behaviour with a scripted model and a
stand-in `gh`; this is the check that the real model makes the right Tool calls and the real `gh`
works inside the container. It takes about two hours of waiting (the Schedule is hourly).

## Before you start

- Colima running (`colima start`), the image built with `gh`: `make container-up` below does both.
- An OpenRouter key with a **credit limit** set on it (M1 has no limits of its own), and a model
  that supports tool calling in `~/pukumahi/config/agent.yaml`.
- A GitHub token that can read the repo's issues (a fine-grained token with *Issues: read* is
  enough).

## Set up

1. `make container-init`, then edit `~/pukumahi/.env`:
   ```
   OPENROUTER_API_KEY=sk-or-...
   GITHUB_TOKEN=github_pat_...
   ```
   (`gh` reads `GITHUB_TOKEN` or `GH_TOKEN`. Use a fine-grained, read-only token: commands run with it in their environment.) Leave `~/pukumahi/config/permissions.yaml` as shipped:
   no rules.
2. `make container-up`. Expect it to end healthy.
3. Check `gh` in the container, which you cannot see from the Mac:
   `docker compose exec agent gh issue list --repo tucktuck101/pukumahi` lists the open issues.
4. Note the real count to compare with later:
   `gh issue list --repo tucktuck101/pukumahi --state open | wc -l` on the Mac.

## 4. An hourly Schedule that asks before each Run

5. Send the request exactly as the milestone words it:
   ```
   uv run pukumahi send "Go read the GitHub open issues for pukumahi and tell me how many are open right now, every hour, ask for approval before each run"
   ```
   Expect: a reply saying what it created, with the cron expression (`0 * * * *`) and the next run
   times in your local time zone. If the model asks a question or does not create a Schedule, rephrase
   once; a model that cannot do this is a finding, not a pass. Fallback to continue the run-through:
   `uv run pukumahi send '/schedule --ask 0 * * * * Read the open GitHub issues for pukumahi and tell me how many are open right now'`.
6. `uv run pukumahi send "/list"`. Expect one line: `schedule`, cron `0 * * * *`, `asks first`, the
   next time on the hour.
7. Open the full-screen CLI (`uv run pukumahi`) and leave it open. At the top of the hour expect:
   a new Thread in the Inbox marked unread, a "New message" notification, and inside the Thread
   an **Approval** for the Run (`run task #N: ...`). Nothing has run yet: no assistant message.
8. Press `y` (approve once). The Run starts. Because `permissions.yaml` is empty the `bash` call
   (`gh issue list ...`) asks for its own Approval: press `a` (**always allow**).
   Expect: the reply gives the count from step 4, and the `gh` call shows collapsed in the Thread.
9. Open `~/pukumahi/config/permissions.yaml`: expect one new `tool: bash` rule with the exact `gh`
   command the model ran.
10. Next hour, approve once again. Expect: the Run goes straight through with no second Approval
    (the Permission from step 8 applies), and again the right count.
11. The hour after, press `n` (**deny**). Expect: the Thread ends with "This run was denied, so it never
    started" and no model call.
12. Leave the following two firings unanswered. Expect: at the second, the first Thread gets a note
    that its Approval was dropped, and only the newest Run has a pending Approval.

## 5. Always allow, on its own

13. Reset the Permission: delete the rule from `permissions.yaml`. In the full-screen CLI ask
    "list the open issues for tucktuck101/pukumahi with gh". Expect an Approval naming the `gh`
    command; answer **always allow**; ask again in a new Thread and expect no Approval.
14. Reset the Permission again. Ask the same, and this time answer `p` (**always allow the
    pattern**): the Approval shows the rule first (`gh issue list *`). Ask again with different
    flags in a new Thread (`--limit 100`, `--json number,title`) and expect no Approval.

## Afterwards

- `uv run pukumahi send "/cancel <id>"` (id from `/list`), then `make container-down`.
- Record any step that did not behave as written here as an issue; note the model used.
