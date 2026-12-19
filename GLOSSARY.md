# Pukumahi

Pukumahi is a template for always-on AI agents: an agent that keeps running, does work on its own as well as when asked, and is talked to from a terminal client.

## Language

### The agent and its client

**Agent**:
The single long-running process that reasons with a model and acts. It keeps running while no one is talking to it, and it can start work on its own.
_Avoid_: Bot, assistant, worker

**CLI**:
The `pukumahi` terminal client a person uses to talk to the **Agent**: a full-screen interactive interface, plus one-shot sends. It is a client only; closing it does not stop the **Agent**.
_Avoid_: TUI client, shell, console

**Thread**:
The persistent history of messages between a person and the **Agent** about one piece of work. It survives restarts and can be continued later.
_Avoid_: Conversation, chat, session

**Inbox**:
The list of **Threads** in the **CLI**, newest activity first, showing which have unread messages.
_Avoid_: Feed, results list, dashboard

**Slash command**:
An instruction typed in the **CLI** starting with `/`, which does the same thing as asking the **Agent** in natural language.
_Avoid_: Command, shortcut

**Notification**:
An alert in the **CLI** that the **Agent** has a new message for the person.
_Avoid_: Alert, ping, push

### Control

**Approval**:
A message in a **Thread** asking the person to approve or deny a step before the **Agent** continues. The step waits until the person answers; a denial ends the **Run**.
_Avoid_: Confirmation, sign-off

**Permission**:
A rule, written by the person, that lets the **Agent** take a kind of action without an **Approval**. With no **Permission**, every action needs an **Approval**.
_Avoid_: Allowlist entry, grant, policy

**Protected path**:
A file or folder in the workspace, named in a built-in list, whose change makes code run on the person's machine later (such as `.git/config` or `package.json`). No **Permission** covers a write to one: it always needs an **Approval**.
_Avoid_: Sensitive file, blocked path

### What the agent can do

**Tool**:
An action the **Agent** can take beyond replying, such as reading or writing a file or running a shell command.
_Avoid_: Function, skill, capability

**Tool user**:
The unprivileged account the commands of the bash **Tool** run as, so that a command can change the workspace but not the **Agent's state**, and cannot use the **Agent**'s own API. It applies when the **Agent** runs as root (the container); a local run keeps the person's own account and has none of that protection.
_Avoid_: Sandbox user, worker account

**Agent's state**:
What only the **Agent** and the person may change, and which no **Tool** reaches: `agent.yaml`, `permissions.yaml`, **Memory** and the database, kept outside the workspace.
_Avoid_: Config, internal files, data folder

**Memory**:
Plain-text notes the **Agent** keeps and reads across **Threads**, so facts it learned in one **Thread** are available in others.
_Avoid_: Knowledge base, long-term memory, context

### Work the agent starts on its own

**Task**:
A standing instruction the **Agent** carries out on its own: a **Schedule**, a **Timer** or a **Watch**.
_Avoid_: Job, routine, automation

**Run**:
One firing of a **Task**. Each **Run** starts a new **Thread** in the **Inbox**.
_Avoid_: Execution, instance

**Schedule**:
A **Task** that runs at set, recurring times.
_Avoid_: Cron job, recurring task

**Timer**:
A **Task** that runs once at a set time.
_Avoid_: Reminder, alarm

**Watch**:
A **Task** that runs when something it observes changes. It checks at an interval the person gave; the **Agent** asks when they did not say.
_Avoid_: Monitor, subscription, hook
