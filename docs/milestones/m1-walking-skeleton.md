# M1: Walking skeleton

An always-on **Agent** you talk to from the **CLI**. Terms are defined in [GLOSSARY.md](../../GLOSSARY.md).

## Scope

### Runtime
- One **Agent** runs continuously in a simple container on Colima (Docker), and keeps running when no **CLI** is open.
- State is kept in SQLite behind a loosely coupled storage interface, so the store can be replaced later.
- The model provider is OpenRouter only, with the model set in config.
- Network access is open. Credentials such as `GITHUB_TOKEN` come from an env file loaded into the container.
- There is no sandbox. The container will later be replaced by a proper sandbox (for example Kata containers).

### Configuration
- `agent.yaml` holds the name, system prompt and model. `permissions.yaml` holds the **Permissions**.
- Both files are on the Mac, mounted into the container, and reloaded live without a restart.
- The workspace is `~/pukumahi/workspace` on the Mac, mounted into the container. Both the person and the **Agent** see the same files.

### CLI
- `pukumahi` opens a full-screen terminal interface (TUI) showing the **Inbox** and **Threads**.
- `pukumahi send "…"` waits for the reply and streams it; `--no-wait` returns the **Thread** ID instead. An **Approval** that comes up during a send is answered at the keyboard.
- Several **CLIs** may be open at once. All of them see the same **Inbox** and **Notifications**.

### Threads, Inbox and Notifications
- Every chat, and every **Run** of a **Task**, is a **Thread** in one **Inbox**, newest activity first.
- **Threads** are unread or read, and can be archived or deleted. Deleting needs no special handling.
- **Tool** calls and their results appear inline in a **Thread**, collapsed by default.
- While a **CLI** is open, new messages arrive live with a **Notification**. While none is open, they wait and show as unread.

### Queues
- **Work in** holds chats, **Run** firings and **Approval** answers that resume a **Run**. Items are processed one at a time, in arrival order.
- Failing work is retried 3 times with growing waits. After that it moves to a dead letter, shown as a failed **Thread** with a **Notification**, and can be retried with `/retry`.
- **Messages out** wait until a **CLI** confirms it received them.

### Tasks
- **Schedules** run at recurring times in the Mac's local time zone. A request in plain language is turned into a cron expression, which is stored and shown; `/schedule` also accepts cron directly.
- **Timers** run once at a set time.
- **Watches** observe a folder in the workspace or a URL by polling, at the interval the request gives. If the request names no interval, the **Agent** asks before creating the **Watch**, and the person always approves the interval of a **Watch** the **Agent** creates before it exists (`/watch` is one step). A **Run** starts only when the content changes.
- Each **Run** starts a new **Thread**.
- The **Agent** creates **Tasks** without asking (apart from the interval of a **Watch**), and says what it created.

### Approvals and Permissions
- Zero trust by default: `permissions.yaml` ships empty, with commented examples.
- A **Permission** is one **Tool** plus a pattern: a command pattern for `bash`, a path pattern for `read` and `write`. Any action no **Permission** matches, reads included, needs an **Approval**.
- **Approval** answers are:
  - approve once;
  - always allow, which approves and adds a matching **Permission**;
  - deny, which ends the **Run**.
- **Tools** cannot modify `permissions.yaml`. It changes only by hand or through an "always allow" answer, which the **Agent** process writes and the model never does.
- A **Task** can be set to "ask before each run". The **Run** then posts an **Approval** and starts only once it is approved.
- If an **Approval** is still pending when its **Task** fires again, the default replaces it with the new **Run**'s **Approval**, and the old **Thread** notes this. Per **Task**, the setting can instead keep the old one and skip the new firing.
- A **Run** waiting for an **Approval** is parked and does not block **Work in**.
- **Approvals** appear inline during a live chat, and in the **Inbox**, with a **Notification**, for background **Runs**.

### Restarts
- An interrupted **Run** goes back to the front of **Work in** and resumes from its last saved step, with a **Notification**.
- A **Tool** call cut off mid-run is run again, so a shell command may run twice. This is accepted for M1.

### Memory and Tools
- **Tools** are `read`, `write` and `bash` against the workspace.
- **Memory** is a folder of Markdown files outside the workspace:
  - a short index is read at the start of each **Thread**, and topic files are read when relevant;
  - the person can edit the files;
  - the **Agent** writes them only through its own `remember` and `forget` **Tools**, which need no **Approval**.

### Slash commands
Each **Slash command** does exactly what the equivalent request in plain language would:

| Area | Commands |
|---|---|
| **Tasks** | `/schedule`, `/timer`, `/watch`, `/list`, `/cancel <id>` |
| **Memory** | `/remember`, `/forget`, `/memory` |
| **Threads** | `/new`, `/open <thread>`, `/archive`, `/delete`, `/retry` |
| Other | `/help` |

## Out of scope

- A sandbox and egress controls.
- Authentication, multiple users and remote access.
- More than one **Agent**.
- Orchestrators and webhooks.
- **Memory** search beyond reading files.
- macOS desktop notifications.
- **Watches** on email inboxes or other services.
- Backup and restore.
- Providers other than OpenRouter.
- Limits on **Run** cost, turns or time. These settings come later; until then, set a credit limit on the OpenRouter key.

## Done when

All of these work end to end:

1. The **Agent** runs in a container on Colima and keeps running with the **CLI** closed.
2. In the TUI, a chat **Thread** gets streamed replies, with **Tool** calls shown inline.
3. `pukumahi send "…"` prints the reply.
4. "Go read the GitHub open issues for pukumahi and tell me how many are open right now, every hour, ask for approval before each run" creates a **Schedule**. Each **Run**:
   - posts an **Approval** to the **Inbox** with a **Notification**;
   - runs when approved;
   - ends when denied;
   - has its unanswered **Approval** replaced at the next firing.
5. With an empty `permissions.yaml`, `gh issue list` asks for **Approval**. "Always allow" adds a **Permission**, and the next time it does not ask.
6. A **Timer** and a folder **Watch** each produce a **Run** **Thread** in the **Inbox**.
7. `/remember` stores a fact that a new **Thread** uses.
8. Restarting the **Agent** mid-**Run** resumes the **Run** and sends a **Notification**. Work that fails 3 times lands as a failed **Thread**.
9. Every **Slash command** matches a plain-language request.
