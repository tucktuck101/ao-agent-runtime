# Always-On Agent Harness

The **Harness** keeps an agent running continuously. It turns things that happen outside into work for the agent.

## Language

### Intake and work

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

**Correlation ID**:
A caller-chosen name for one logical operation across retries. It binds to exactly one **Work item** and one **Result**, and **Triggers** with different IDs are never merged.
_Avoid_: Request ID, idempotency key

**Run**:
The agent processing one **Work item**, from handing it over until the agent has settled with no automatic work left.
_Avoid_: Turn, execution, invocation

**Session**:
The complete, append-only history a **Run** takes place in. Several **Runs** can share one **Session**. Entries are not edited or removed, with two audited exceptions: redaction of an entry to honour an erasure, and deliberate deletion of a whole **Session**, each leaving a content-free audit record.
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
A unit of **Application** code that registers tools, hooks, **Triggers**, schedules and outbound delivery formats with the **Harness**. It cannot register inbound **Channels**, and it holds no secrets.
_Avoid_: Plugin, module, add-on

**Channel**:
A way for people or systems to reach the agent: it delivers **Triggers** in and carries **Results** and requests out. Inbound webhook-style **Channels** run as adapters in the **Ingress gateway**; polling sources run as separate connectors beside it.
_Avoid_: Interface, connector, integration, adapter

**Human request**:
A request the agent needs a person to resolve before it can continue: an approval that gates an effect, answerable only by an **Operator principal** holding the approve right, or a question, answerable by the person asked, whose answer is information and never authority. It falls back to a default when it expires.
_Avoid_: Prompt, ask, interrupt, HITL request

**Parked run**:
A **Run** suspended while it waits on a **Human request**. The answer moves the same **Work item** from parked to resumable; no new **Work item** is created.
_Avoid_: Paused, blocked, waiting run

**Objective**:
A standing goal the agent pursues across many **Runs**. It has a status, a progress checklist and an optional review schedule. The agent can only propose that it is done; an independent check confirms it.
_Avoid_: Goal, task, mission, target

**Budget**:
A limit on what the agent may spend: turns, cost or time for one **Run**, or cost per day for the agent, an **Objective** or a schedule. An agent has no daily **Budget** until one is configured. Reaching a **Budget** stops or defers work.
_Avoid_: Quota, limit, cap (as nouns for the concept)

**Outcome**:
How a **Run** ended, from a person's point of view: nothing to report, a report, an alert, or failed. **Channels** decide what to deliver based on it. It is one field of a **Result**.
_Avoid_: Status, response

**Result**:
The machine-readable terminal record of a **Work item**: status, **Outcome**, typed fields, trust, signed provenance and artefact links. Orchestrators branch on it.
_Avoid_: Response, output

**Sub-run**:
A child **Run** started by a parent **Run** to do part of its work, in its own **Session**. It never has more trust, tools or **Budget** than its parent, and returns only a summary.
_Avoid_: Subagent, child agent, worker

### Execution

**Incarnation**:
One life of the **Harness** process, from registration with the **Data layer** until it exits. A running **Work item** is owned by an **Incarnation**.

**Epoch**:
A per-**Work item** counter that increases at every change of ownership. Every run-scoped write carries the **Epoch** it was authorised under, so a stale writer is refused.

**Suspect**:
A **Work item** that was running when an **Incarnation** died uncleanly and has not yet survived a solo resumption.

**Runtime environment**:
An isolated container in which part of an agent runs: the **Harness** container, or a **Tool runner**. Neither holds effect credentials or has general internet access.
_Avoid_: Runtime (on its own), sandbox, pod, host

**Tool runner**:
The container, one per **Slot**, that executes every untrusted process or file operation a tool performs. It holds no credentials and no **Harness** code, and its only network route is the **Broker**.
_Avoid_: Sandbox, subprocess

**Slot**:
One **Tool runner** with its own **Scratch area** and its own link to the **Broker**. A **Run** is bound to one **Slot** while it executes tools.

**Workspace area**:
A persistent, named directory declared per agent (for example a repository clone). A **Run** attaches to it on demand, one writer at a time, and what it reads from it is recorded as provenance.
_Avoid_: Volume, workspace (on its own)

**Scratch area**:
The per-**Run** workspace: empty at the start of the **Run** and deleted after it.

### Trust and egress

**Trust level**:
How far a piece of content or its origin is trusted: operator, user or external. It does not limit which tools a **Run** may use; it feeds the **Run**'s **Exposure**, **Memory** labelling and the minimum rule across agents.
_Avoid_: Trust label, privilege, clearance

**Exposure**:
A per-**Run** level, derived by the **Data layer**: the lowest **Trust level** among everything delivered to the **Run**. It never changes tools and does not decide whether a credentialed action asks; it labels external-derived **Memory**, sets the trust of signed **Results** and is shown to approvers. It cannot be lowered by the **Run**.
_Avoid_: Taint

**Effect class**:
What a tool call can change: nothing (read), only the workspace, the agent's own **Memory** (memory), the outside world (external), or something irreversible (destructive). A tool also declares whether its arguments or data leave the host (the egress flag). Approval rules are written against effect classes. Every credentialed action asks for approval unless a destination's `auto_effects` lists it; `auto_effects` is empty by default and an approver can add an effect with "always allow", never a destructive one while `egress.always_allow_forbidden` lists it (default `[destructive]`).
_Avoid_: Risk level, permission level, tool category

**Sink**:
Any place where data or effects leave the agent's boundary: a **Broker** request, a **Channel** delivery, a **Result** report or a **Human request** notification. Trust is enforced at **Sinks**.

**Broker**:
The **Platform** component that is the only network route of a **Tool runner**, holds every effect credential and injects it, and applies each agent's **Destination allowlist** to every request. It is also called the egress broker.
_Avoid_: Proxy (on its own), gateway

**Destination allowlist**:
The operator-owned, per-agent list of hosts and destinations (a git organisation, a chat channel, a callback path) that the **Broker** may reach, each with the effects that need no approval.
_Avoid_: Whitelist, egress policy

**Permit**:
A short-lived server-side record that lets the **Broker** perform one approved effect. It is created when an approval is consumed.

**Ceiling**:
The highest **Trust level** an ingress credential may stamp on a **Trigger**.

**Attestation**:
A signature by the **Data layer** over a **Result**'s trust and content digests, which the agent's runtime cannot produce. A receiving agent takes the minimum of it and the ingress **Ceiling**.

### Memory

**Memory**:
What the agent has learned across **Sessions**: curated, revisable knowledge, each piece traceable to the **Session** entries it came from and labelled with its **Trust level**. **Memory** derived from external content is kept and shown quoted as data, and counts towards the reading **Run**'s **Exposure**. **Sessions** are the evidence; **Memory** can be re-derived from them.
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

### Data platform and operations

**Platform**:
The shared deployment of the **Data layer** and its companions that serves every agent of a factory: **Ingress gateway**, data service, **Delivery worker**, **Broker**, database server and backup.
_Avoid_: Data plane, backend

**Data layer**:
The boundary that holds all durable state (**Sessions**, **Memory**, queues, audit, blobs) and serves it only through an API, with explicit **Grants** per credential. It is provided by the **Platform**.
_Avoid_: Database, store, backend, persistence layer

**Grant**:
An explicit permission for one credential to read or write something in the **Data layer**, such as a **Memory** scope, its **Sessions**, a blob area or a document store. Nothing is allowed without one.
_Avoid_: Permission, role, ACL, access

**Ingress gateway**:
The **Platform** entry point through which **Triggers** reach an agent, authenticated by an ingress credential with a trust **Ceiling**.

**Delivery worker**:
The **Platform** process that sends **Results** to **Callbacks** and **Channel** deliveries, retrying until acknowledged.

**Callback**:
An operator-registered HTTPS destination to which the **Delivery worker** posts signed **Results**.
_Avoid_: Webhook (on its own)

**Operator principal**:
A named person known to the **Platform**, with roles per agent. Approvals, promotions and config changes are recorded against an **Operator principal**.
_Avoid_: Admin, operator account

**Service credential**:
A credential held by a system (the orchestrator, a connector) with scoped roles. It can never approve a **Human request**.
_Avoid_: API key, bot account

**Relay**:
A credentialed integration that fronts people, such as a chat app, and may assert an end user's identity within bounds the operator fixed.

**Checkpoint**:
A fleet-wide consistent point in time from which the **Platform** can be restored.

**Recovery mode**:
The fail-closed state an agent is in after a restore or import until an operator opens it.

**Ledger**:
The append-only, hash-chained record kept outside the databases that survives a restore.

**Lineage ID**:
An identifier carried by **Results**, artefacts and **Work items** that records which derived content descends from which source, so an erasure can follow it across agents.
