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
A unit of work the runtime hands to the agent because of a **Trigger**. It has a priority and waits in the queue until a **Run** claims it.
_Avoid_: Task, job, request

**Correlation ID**:
The name every **Trigger** submitted to the intake or operator API carries for one logical operation across retries: chosen by the caller, or minted by `pukumahi run`. Schedule firings have none. It binds to exactly one **Work item** and one **Result**. A repeat with the same content returns the existing **Work item**; the same ID with different content is refused (`409`). **Triggers** are never merged or coalesced.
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
A unit of **Application** code that registers tools and hooks with the **Harness**; it cannot register schedules (those come only from `agent.yaml` and from approved **Objectives**) or inbound paths. It holds no secrets.
_Avoid_: Plugin, module, add-on

**Human request**:
A request the agent needs a person to resolve before it can continue, of exactly two kinds: an `approval` of one tool call (`allow_once`, `always_allow` or `deny`; `always_allow` only for an `admin`, and never for a skill install, an **Objective** approval or a destructive effect), answerable only by an **Operator principal** whose role is `approver` or `admin` through `pukumahi approve`, or a `question`, answered through `pukumahi answer` by any `approver` or `admin` (it has no addressee; one per-agent cap bounds the open questions), whose answer is information and never authority (it is stamped at the answering credential's ceiling, `operator`). It falls back to a default when it expires. A blocked **Work item** is not a **Human request**: an operator resolves it with `pukumahi work` or `pukumahi recovery review`, and an **Erasure hold** also ends it.
_Avoid_: Prompt, ask, interrupt, HITL request

**Parked run**:
A **Run** suspended while it waits on a **Human request**. The answer moves the same **Work item** from parked to resumable; no new **Work item** is created.
_Avoid_: Paused, blocked, waiting run

**Objective**:
A standing goal the agent pursues across many **Runs**. It has a status, a progress checklist and, once approved, an optional review schedule. The agent can only propose that it is done; an independent check confirms it.
_Avoid_: Goal, task, mission, target

**Budget**:
A limit on what the agent may spend in one **Run**: turns, cost or time. Each model call is charged when it settles, and reaching the **Budget** stops the **Run**, which can overshoot by at most one call. A per-day cap is a later feature.
_Avoid_: Quota, limit, cap (as nouns for the concept)

**Outcome**:
How a **Run** ended, from a person's point of view: nothing to report, a report, an alert, or failed. The orchestrator decides whom to notify from it. It is one field of a **Result**.
_Avoid_: Status, response

**Result**:
The machine-readable terminal record of a **Work item**: status, **Outcome**, typed fields and artefact references. It carries no trust field: every **Result** is `external`. Orchestrators branch on it. Erasing a **Result** leaves an erased form that keeps only its identifiers, status and erasure time.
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

**Recovery claim**:
What an **Incarnation** takes when it registers: it becomes the new owner of the **Work item**, the **Epoch** increases by one and the item is `recovering`. Only repair entries (interrupted tool results, the recovery marker) may be written until the item moves to `running` or `blocked`.

**Runtime environment**:
An isolated container in which part of an agent runs: the **Harness** container, or a **Tool runner**. Neither holds effect credentials or has general internet access.
_Avoid_: Runtime (on its own), sandbox, pod, host

**Tool runner**:
The container, one per **Slot**, that executes every untrusted process or file operation a tool performs. It holds no credentials and no **Harness** code, and its only network route is the **Broker**.
_Avoid_: Sandbox, subprocess

**Slot**:
One **Tool runner** with its own **Scratch area**, its own **Private areas** and its own link to the **Broker**. A **Run** is bound to one **Slot** while it executes tools.

**Private area**:
A persistent, named directory declared in `agent.yaml` (for example a repository clone) and instantiated once per **Slot**. It persists across that **Slot**'s **Runs** and is never shared with another **Slot**. Its content is always `external`: an area carries no trust label.
_Avoid_: Workspace area, shared area, volume

**Scratch area**:
The per-**Run** workspace: empty at the start of the **Run** and deleted when the **Run** ends. It is not backed up.

### Trust and egress

**Trust level**:
How far a piece of content or its origin is trusted: `operator` or `external`. It does not limit which tools a **Run** may use; it feeds **Memory** labelling and the rule across agents. Everything a **Run** writes is `external`; `operator` trust comes only from the operator surface (`pukumahi memory add`, and the input parts of an operator **Trigger** as stamped at intake).
_Avoid_: Trust label, privilege, clearance

**Effect class**:
What a tool call can change: nothing (read), only the workspace, the agent's own **Memory** (memory), the outside world (external), or something irreversible (destructive). A tool also declares whether its arguments or data leave the host (the egress flag). Approval rules are written against effect classes. Every credentialed action asks for approval unless a destination's `auto_effects` lists it; `auto_effects` is empty by default and an `admin` can add an effect shape (destination and effect class) with `always_allow`, never a destructive one.
_Avoid_: Risk level, permission level, tool category

**Sink**:
Any place where data or effects leave the agent's boundary: a **Broker** request, a **Result** or event delivery to a **Callback**, or an **Outcome** report. Trust is enforced at **Sinks**.

**Broker**:
The **Platform** component that is the only network route of a **Tool runner**, holds every effect credential and injects it, and applies each agent's **Destination allowlist** to every request. It also runs the **Delivery module**. It is also called the egress broker.
_Avoid_: Proxy (on its own), gateway

**Broker adapter**:
The **Broker** component that understands one kind of destination (git, a JSON API, a package registry), builds the outbound request itself from the **Canonical operation** (method, URL, body and a closed set of headers; the caller's headers are never forwarded on effect requests) and recomputes the operation's digest at send.
_Avoid_: Connector, integration

**Destination allowlist**:
The operator-owned, per-agent list of hosts and destinations (a git organisation, a chat channel, a callback path) that the **Broker** may reach, each with the effects that need no approval.
_Avoid_: Whitelist, egress policy

**Canonical operation**:
The method, URL and canonical body (or repository, git ref and commit) of one outbound effect request, derived by pure templating over the stored tool arguments and the tool's declaration in the shared contracts module. The data service derives it when it creates the **Human request** and the **Broker** recomputes it at send. Its digest is what an approval binds.

**Permit**:
A short-lived server-side record that lets the **Broker** perform one approved effect. It carries the digest of the **Canonical operation**, and the **Broker** refuses a request whose recomputed digest differs.

**Ceiling**:
The highest **Trust level** a credential may stamp on a **Trigger**. A **Trigger** carries no trust declaration of its own: the **Ceiling**, a function of the credential's kind, is the stamp. The orchestrator's **Service credential** has a fixed **Ceiling** of `external`, so one agent's **Result** reaches the next as ordinary external content.

### Memory

**Memory**:
What the agent has learned across **Sessions**: curated, revisable knowledge, each piece traceable to the **Session** entries it came from and tagged with its **Trust level**. Everything a **Run** writes to **Memory** is `external`, and a **Run** may supersede or forget only `external` items; `operator` **Memory** comes only from `pukumahi memory add`. **Memory** derived from external content is kept and shown quoted as data. **Sessions** are the evidence; **Memory** can be re-derived from them.
_Avoid_: Knowledge base, context, history, recall

**Run note**:
A short structured account the agent writes at the end of a **Run**: what happened, what it learned and what is still open. It is the main source for new **Memory**.
_Avoid_: Summary, recap, handoff (a handoff note is a **Context policy** artefact)

**Fact**:
A small, append-only piece of **Memory**: one statement with its source, **Trust level**, scope, when it was true and when it was learned.
_Avoid_: Memory item, note, record

**Observation** (Later):
A consolidated belief about one topic, built from **Facts** and citing them. When new **Facts** contradict it, it is superseded by a revised version rather than overwritten.
_Avoid_: Summary, insight, belief, mental model

**Entity**:
A person, organisation, system or thing that **Facts** are about, recognised as the same one across different names. **Entities** link **Facts** together.
_Avoid_: Node, subject (except as a **Memory** scope), object

**Read set**:
The typed IDs of everything the data service served to one **Run** through a governed read (**Facts**, **Session** entries, **Objective** checklist entries and blobs), recorded in the read's `tool_result` **Session** entry (`origin.items`) in the transaction that serves the read. It is a property of **Session** entries, not a separate table. An erasure's deletion cascade follows those entries (a **Run** is never traced by what it read: the **Erasure hold** cancels every non-terminal **Run** of the agent).

**Erasure hold**:
The state an erasure of any kind (subject, `--session` or redaction) puts one agent in. A subject erasure holds an agent only after an operator has confirmed hits on it, during a pass of its reviewed loop (every pass scans all retained content of every registered agent, held or not, and the review runs with no hold; an agent with no confirmed hits is never held); a `--session` erasure or redaction holds the one agent it names. In the hold transaction the confirmed set is revoked, deliveries are paused, new claims stop, an area reset is created for each slot of the agent, and every non-terminal **Run** of the agent is cancelled with the one reason `erased` (with `effects_unknown` when an external or destructive effect had started), which deletes its **Scratch area** and stashes; a correlated **Work item** ends `failed` with that reason, and the orchestrator may retry it at once unless its **Result** carries `input_erased` (a held agent queues the retry, and a later pass may cancel it again). The hold is released when that agent's purge commits. The subject loop ends when a review closes with no confirmed hit, every **Private area** copy of every agent has been reset and acknowledged (a slot that a Run of the fixed wait set unbinds from or ends on is reset again), and every **Run** that was non-terminal when the area reset tasks were created has ended (a fixed set). Areas hold copies of upstream sources and what **Runs** wrote there: a refill from an upstream that still contains the subject is new ingestion, outside the erasure. The hold has no human step and alerts after 15 minutes. One erasure is active per platform; further requests queue.

### Data platform and operations

**Platform**:
The shared deployment of the **Data layer** and its companions that serves every agent of a factory: data service, **Broker**, database server and backup.
_Avoid_: Data plane, backend

**Data layer**:
The boundary that holds all durable state (**Sessions**, **Memory**, queues, audit, blobs) and serves it only through an API, with explicit **Grants** per credential. It is provided by the **Platform**.
_Avoid_: Database, store, backend, persistence layer

**Grant**:
An explicit permission for one credential to read or write something in the **Data layer**, such as a **Memory** scope, its **Sessions** or a blob area. Nothing is allowed without one.
_Avoid_: Permission, role, ACL, access

**Delivery module**:
The part of the **Broker** process that sends **Results** and events to **Callbacks**, delivering at least once: a delivery is complete on a `2xx` answer or when the 72-hour delivery window ends.

**Callback**:
An operator-registered HTTPS destination to which the **Delivery module** posts **Results**, signed as Standard Webhooks.
_Avoid_: Webhook (on its own)

**Result cursor generation**:
The `generation` half of a **Result** cursor `(generation, seq)`. It is an opaque random token per agent, minted when a restore is detected and on every per-agent import; clients compare it only for equality. A client presenting a cursor whose generation differs from the current one gets `409 cursor_generation_stale`, re-reads from the start and dedupes by `result_id`.

**Operator principal**:
A named person known to the **Platform**, identified by an Ed25519 key pair (`pukumahi keygen`; an `admin` registers the public key; the CLI obtains each 15-minute token by sending one signed login assertion naming the pinned platform ID, with no challenge round trip, and pins the platform ID per server), with one of three fixed roles per agent: `viewer` (read-only, through `pukumahi inspect`), `approver` or `admin`. A token carries its key ID and every request checks that the key is still registered, so removing a key cuts access at once; disabling the principal is the full cut-off. Approvals, erasures, `always_allow` answers and role changes (the last three need `admin`) and config changes are recorded against an **Operator principal**.
_Avoid_: Admin, operator account

**Service credential**:
A credential held by a system (the orchestrator or a script) with scoped rights. It belongs to a **Service principal**, and it can never approve a **Human request**.
_Avoid_: API key, bot account

**Service principal**:
The stable identity of one agent's orchestrator integration, distinct from any single credential. A service's `actor_id` is its **Service principal**. **Service credentials** belong to it, and rotating one issues a new credential for the same **Service principal**. Correlations, cancelling its own work, reading its own **Results**, intake grants and the intake rate limit are by **Service principal**, so they survive rotation, a parked **Run** and a router restart; the ID of the issuing credential stays on records for audit.
_Avoid_: Service account, bot user

**Recovery mode**:
The fail-closed state an agent is in after a restore or import until an operator opens it. Every **Work item** that had started is blocked, queued items stay queued, no claim is made (the claim transaction refuses while the mode is set), every open or answered approval is invalidated, open questions are held and **Private areas** are reset. It is the value `agent_state.mode = 'recovery'`, the only recovery flag; only `pukumahi recovery open` ends it, and the Harness start-up does not. While the restore flag `restore_pending` is set (set when a restore is detected, cleared once the restore steps have completed; `pukumahi upgrade finish` is refused while any agent has it set), the agent cannot be opened. After a fleet restore it is refused until policy has been re-applied with `pukumahi deploy`.

**Ledger**:
The append-only, hash-chained record of erasures and security events, kept outside the databases so that erasures and security events (key and role changes, disabled principals, revocations) are re-applied after a restore or import. Built in M5 with the erasure foundation. It is the only hash-chained record.
