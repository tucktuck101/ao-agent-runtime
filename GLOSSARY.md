# Always-On Agent Harness

The **Harness** keeps an agent running continuously. It turns things that happen outside into work for the agent.

## Language

**Harness**:
The always-on agent engine this project provides. It runs the agent loop and has the always-on capabilities built in.
_Avoid_: Runtime (on its own), wrapper, SDK, Pi

**Application**:
What one project builds on the **Harness** to give its agent a purpose: configuration, skills, extensions and tools.
_Avoid_: App layer, plugin, user code

**Trigger**:
Something that happened outside the agent and may need its attention: an inbound message, an external event or a schedule firing.
_Avoid_: Event (when meaning the cause), signal

**Work item**:
A unit of work the runtime hands to the agent because of a **Trigger**. It has a priority and a delivery mode: steer the current **Run**, follow after it, or wait in the queue.
_Avoid_: Task, job, request

**Run**:
The agent processing one **Work item**, from handing it over until the agent has settled with no automatic work left.
_Avoid_: Turn, execution, invocation

**Session**:
The complete, append-only history a **Run** takes place in. Several **Runs** can share one **Session**. Entries are never edited or removed; a whole **Session** can only be deleted deliberately, with an audit record.
_Avoid_: Conversation, thread, chat, transcript

**Session strategy**:
The rule that decides which **Session** a **Work item** joins: a fresh one, or an existing one continued by a shared key.
_Avoid_: Memory strategy

**Context**:
What the model is actually shown on one call, built from a **Session** by the **Context policy**. It is usually smaller than the **Session**.
_Avoid_: Prompt, history, memory, window

**Context policy**:
The rule that builds the **Context** from a **Session**: clearing old tool results, compacting older turns, or resetting from a handoff note.
_Avoid_: Compaction (as the general term), memory management

**Extension**:
A unit of **Application** code that registers tools, hooks, **Triggers** and schedules with the **Harness**.
_Avoid_: Plugin, module, add-on

**Channel**:
A way for people or systems to reach the agent: it delivers **Triggers** in and carries results and requests out.
_Avoid_: Interface, connector, integration, adapter

**Human request**:
A question or approval the agent needs from a person before it can continue. It is answered through a **Channel**, or falls back to a default when it expires.
_Avoid_: Prompt, ask, interrupt, HITL request

**Parked run**:
A **Run** suspended while it waits on a **Human request**. The answer arrives as a **Work item** that resumes the **Run**'s **Session**.
_Avoid_: Paused, blocked, waiting run

**Objective**:
A standing goal the agent pursues across many **Runs**. It has a status, a progress checklist and an optional review schedule. The agent can only propose that it is done; an independent check confirms it.
_Avoid_: Goal, task, mission, target

**Budget**:
A limit on what the agent may spend: turns, cost or time for one **Run**, or cost per day for the agent, an **Objective** or a schedule. Reaching it stops or defers work.
_Avoid_: Quota, limit, cap (as nouns for the concept)

**Trust level**:
How far a **Work item**'s origin is trusted: operator, user or external. It decides which tools its **Run** may use.
_Avoid_: Trust label, privilege, clearance

**Effect class**:
What a tool call can change: nothing (read), only the workspace, the agent's own **Memory** (memory), the outside world (external), or something irreversible (destructive). Approval rules are written against effect classes.
_Avoid_: Risk level, permission level, tool category

**Outcome**:
How a **Run** ended, from a person's point of view: nothing to report, a report, an alert, or failed. **Channels** decide what to deliver based on it.
_Avoid_: Result, status, response

**Sub-run**:
A child **Run** started by a parent **Run** to do part of its work, in its own **Session**. It never has more trust, tools or **Budget** than its parent, and returns only a summary.
_Avoid_: Subagent, child agent, worker

**Memory**:
What the agent has learned across **Sessions**: curated, revisable knowledge, each piece traceable to the **Session** entries it came from. **Sessions** are the evidence; **Memory** can be rebuilt from them.
_Avoid_: Knowledge base, context, history, recall

**Run note**:
A short structured account the agent writes at the end of a **Run**: what happened, what it learned and what is still open. It is the main source for new **Memory**.
_Avoid_: Summary, recap, handoff (a handoff note is a **Context policy** artefact)

**Fact**:
A small, append-only piece of **Memory**: one statement with its source, **Trust level**, scope, when it was true and when it was learned.
_Avoid_: Memory item, note, record

**Observation**:
A consolidated belief about one topic, built from **Facts** and citing them. When new **Facts** contradict it, it is superseded by a revised version rather than overwritten.
_Avoid_: Summary, insight, belief, mental model

**Entity**:
A person, organisation, system or thing that **Facts** are about, recognised as the same one across different names. **Entities** link **Facts** together.
_Avoid_: Node, subject (except as a **Memory** scope), object

**Runtime environment**:
The isolated container or microVM an agent's **Harness** runs in. By default it can reach only its own workspace files and the **Data layer**.
_Avoid_: Runtime (on its own), sandbox, pod, host

**Data layer**:
The separate boundary that holds all durable state (**Sessions**, **Memory**, queues, audit, blobs) and serves it only through an API, with explicit grants per **Runtime environment**.
_Avoid_: Database, store, backend, persistence layer

**Grant**:
An explicit permission for one **Runtime environment** to read or write something in the **Data layer**, such as a **Memory** scope, its **Sessions**, a blob area or a queue. Nothing is allowed without one.
_Avoid_: Permission, role, ACL, access
