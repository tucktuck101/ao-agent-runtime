# Adversarial design review

## 1. Verdict

**The design is not implementation-ready.** Its strongest guarantees—safe lease takeover, workspace isolation, consistent restoration, inherited memory trust, and bounded spending—are asserted without the mechanisms needed to make them true. Several ordinary events, including a five-minute process stall, a deployment while approval is pending, and garbage collection during backup, expose correctness or security failures. Server-side atomic domain operations and keeping database transactions off the HTTP boundary are correct decisions, but they do not close these gaps.

**Evidence:** I read all requested documents in full and checked load-bearing external claims against primary sources. Repository claims and external facts identified as verified below were inspected; failure scenarios are **[INFERENCE]** from the documented design, not observed implementation failures. No repository files were modified and no checks were executed.

## 2. Findings table

References to **TD-n** and **M-n** identify numbered decisions in [`docs/design/technical-decisions.md`](docs/design/technical-decisions.md).

| ID | Severity | Area | Claim attacked — location | Failure scenario **[INFERENCE]** | Suggested fix |
|---|---|---|---|---|---|
| CX-01 | Critical | Concurrency | Visibility timeout implements ownership — TD-13, lines 66–67; ADR-0009, “Shared store” | A stalled worker resumes after takeover, renews or archives the replacement worker’s message, and continues making changes. | Specify fencing generations, conditional ownership checks on every mutation, and effect-execution fencing. |
| CX-02 | Critical | Isolation | Subprocesses are confined and credential-free — ADR-0005, lines 3–8; ADR-0008, line 3 | Arbitrary shell code reaches Harness credentials, sibling processes, or service sockets because directory confinement and environment scrubbing are not an OS isolation design. | Choose mandatory filesystem, process, network, credential, and resource isolation mechanisms; fail closed when unavailable. |
| CX-03 | Critical | Trust/memory | Memory inherits source trust — ADR-0010, line 3; TD-18 | Hostile content read during an operator Run is rewritten into an operator-trusted Run note, then retained without quarantine. | Propagate context provenance through generated entries and maintenance jobs, or conservatively taint the Run. |
| CX-04 | Critical | Backup/recovery | Database-first copying is “always consistent”; journal reconciles divergence — TD-14; M-6 | GC removes a blob needed by the database snapshot; separately, effects after that snapshot are absent from its journal but present in the later workspace copy. | Use coordinated checkpoints, backup manifests and GC pins; define restoration reconciliation explicitly. |
| CX-05 | Major | Fleet recovery | Another agent can take over interrupted work — ADR-0009, “Shared store”; TD-14 | The replacement has the Session but not the failed runtime’s workspace, dependencies, or exact tool implementation. | Define execution compatibility and durable workspace handoff, or restrict takeover to recoverable workspace owners. |
| CX-06 | Major | Human requests/session ordering | One Run per Session; answers enqueue resumption; FIFO per Session — TD-13; architecture “Human-in-the-loop”; roadmap M2 | A parked Run retains its Session lock and blocks its own answer, or releases it and allows intervening work to invalidate its continuation. | Specify the durable park/resume state machine, Session reservations, ordered admission, and control-message bypasses. |
| CX-07 | Major | Approval/versioning | Argument hashes bind approval; mismatched work continues under new configuration — architecture lines 66 and 75 | Identical arguments invoke a changed tool, account, server, or script after deployment, using approval granted for the old action. | Bind approval to execution identity and relevant versions; invalidate and reapprove changed actions. |
| CX-08 | Major | Authorization | `SET LOCAL ao.agent_id` makes service bugs unable to leak rows — TD-9, line 53 | An identity-binding bug sets the wrong agent context; RLS authorizes the same wrong identity. Simple agent equality also blocks intentionally shared scopes. | Narrow the guarantee and specify identity binding, shared-resource ownership, and scope-aware database authorization. |
| CX-09 | Major | Queue tenancy | Every table has `agent_id`; unmodified pgmq functions serve fixed shared queues — TD-9, TD-11, TD-13 | pgmq queue/archive tables lack that column, leaving the promised second authorization layer absent or breaking queue operations when added incorrectly. | Specify and test the exact pgmq schema/policy adaptation, including archive and administrative paths. |
| CX-10 | Major | Budgets | Reserving before calls prevents overspending — ADR-0009, line 5; data requirements §6 | A provider bills a timed-out call whose usage never commits; a retry or replacement spends the released reservation again. | Define durable attempt reservations, uncertain-charge accounting, retry ownership, settlement and daily-boundary rules. |
| CX-11 | Major | Deletion/privacy | Deletion is immediate and cascades through derived state — ADR-0011, “Scope, trust and deletion”; M-5 | A forgotten Fact is regenerated from retained Sessions; in-flight maintenance or restoration reintroduces deleted data; copies remain in other durable records. | Add tombstones, deletion epochs, worker barriers, restore replay and an explicit deletion inventory. |
| CX-12 | Major | Evidence retention | Sessions remain rebuildable while blobs expire — ADR-0011, “Evidence”; TD-14; data requirements §8 | Permanent Session references either prevent blob expiry forever or become dangling references that defeat later re-extraction. | Distinguish evidence pins from historical references and explicitly represent expired evidence. |
| CX-13 | Major | Search/scalability | Scope filtering precedes ranking and per-agent indexes prevent noisy neighbors — TD-15 | Selective HNSW searches lose recall or scan heavily; one large agent exceeds limits within its own partition; depth-two graph queries still explode. | Specify physical layouts, bounded candidate generation, filtered-search strategy, query limits and measurable capacity targets. |
| CX-14 | Major | Scheduling/fairness | One-level aging means low-priority work “cannot starve” — TD-13, line 65 | Continuous high-priority traffic indefinitely excludes an aged item promoted only to normal priority, potentially across the fleet. | Define starvation bounds and tenant fairness; reserve control capacity and publish queue-age metrics. |
| CX-15 | Major | Deployment/operability | Forward-only transactional migrations plus exact schema matching support the shared service — TD-4 | Rolling deployment spans incompatible versions; a fleet-wide schema change strands old instances, and transactional migration rules cannot perform concurrent index builds. | Define expand/contract compatibility, online DDL, rollback/restore procedures and fleet upgrade sequencing. |
| CX-16 | Major | Memory/scope/evaluation | Full hybrid memory architecture is settled; real-model scenario evaluation is deferred — ADR-0011; TD-18; roadmap M5 and final paragraph | Useful details excluded from Run notes or quiet Runs cannot be found through the specified memory surface; complexity lands before its advantage is demonstrated. | Make raw-evidence retrieval a baseline and gate advanced memory on representative quality, safety, latency and cost evaluations. |
| CX-17 | Major | Observability/privacy | Content capture defaults on while following GenAI conventions — architecture “Observability”; YAML telemetry defaults; TD-20 | Sensitive tool results and private content leave the data boundary through OTLP, outside its grants, deletion and backup rules. | Default capture off; specify exporter trust, content limits, redaction and retention/deletion policy. |
| CX-18 | Minor | External factual accuracy | CloudNativePG publishes pgvector for 18 but not 19 — TD-2; M-7 | Upgrade planning is based on a dependency limitation that had already been removed. | Correct the rationale; retain PostgreSQL 18 only as a deliberate compatibility policy. |
| CX-19 | Minor | Credential lifecycle | Short-lived tokens avoid indefinitely valid leaked keys — ADR-0014, “Considered Options”; TD-8 | A stolen static bootstrap secret mints fresh tokens indefinitely despite each JWT’s fifteen-minute expiry. | State the actual threat reduction and define bootstrap rotation, revocation and incident response. |

## 3. Detailed findings

### CX-01 — Critical: Visibility is not ownership, and ownership is not fencing

**Location:** `docs/design/technical-decisions.md:66–67` — TD-13; `docs/adr/0009-concurrent-runs-and-shared-store.md:6`.

**Verified:** ADR-0009 requires owner tokens, but the concrete queue mechanism names pgmq visibility timeouts and `set_vt`. The inspected [pgmq implementation](https://github.com/pgmq/pgmq/blob/main/pgmq-extension/sql/pgmq.sql) renews visibility and archives messages by queue and message ID; those operations do not require a receipt handle or ownership generation.

**Failure scenario [INFERENCE]:** Worker A stalls for six minutes after starting a slow tool. B claims the visible message and begins recovery. A resumes and successfully heartbeats using `set_vt`, appends results, or archives B’s work. A Session lock does not solve this unless its ownership and expiry are coupled to the same fencing generation. Nor does rejecting A’s later database writes undo its already-issued external action.

**Suggested fix:** Specify a monotonically increasing claim generation and require it on heartbeats, Session appends, journal starts/completions, completion and archival. Reject expired ownership atomically. Define how tool execution is stopped or fenced during takeover; use downstream idempotency or reconciliation where an already-running external operation cannot be fenced. An owner token mentioned in an ADR is not a complete protocol.

### CX-02 — Critical: The actual tool security boundary is missing

**Location:** `docs/adr/0005-layered-tool-isolation.md:3–8`; `docs/adr/0008-no-internet-until-web-capability.md:3`; `deploy/docker/README.md` — “Planned properties.”

The design describes desired outcomes—confined subprocesses, scrubbed environments, no network—but does not select the enforcement boundary. A non-root process inside the same container is not isolated from another process merely because it starts in a different directory.

**Failure scenario [INFERENCE]:** A prompt-injected shell reads accessible process information, traverses outside its working directory, connects to a local socket, or interferes with another Run. Removing inherited environment variables does not itself protect the Harness’s environment, mounted bootstrap secret, open descriptors or provider client. Network isolation must also cover local communication paths, not just internet routes.

**Verified:** The cited [Anthropic sandbox design](https://www.anthropic.com/research/claude-code-sandboxing) explicitly uses OS enforcement such as bubblewrap or Seatbelt. It does not treat directory conventions and container non-root execution as the boundary.

**Suggested fix:** Choose the executor security model before the vertical slice: filesystem mounts and symlink handling, process visibility, UID relationships, descriptor inheritance, socket access, namespace restrictions, subprocess-tree termination and CPU/memory/PID limits. Unsupported isolation must prevent tool execution rather than silently degrade.

### CX-03 — Critical: Run notes launder trust across the memory boundary

**Location:** `docs/adr/0006-trust-level-gates-tool-policy.md:8`; `docs/adr/0010-memory-inherits-trust-external-quarantined.md:3`; TD-18.

ADR-0006 explicitly admits that trusted Runs can consume untrusted data without losing their privileges. ADR-0010 then promises source-trust inheritance, while TD-18 preferentially extracts from model-written notes rather than the original material. No rule connects the note’s trust to everything that influenced it.

**Failure scenario [INFERENCE]:** An operator asks the agent to inspect an issue through MCP. The issue contains malicious instructions or false operational guidance. The operator Run writes that guidance into its Run note. Extraction cites the note, sees operator-origin evidence, and stores an active Fact. Later consolidation and recall give the attacker persistence without promotion.

The same problem crosses keyed Sessions, compaction summaries and handoff notes. Labelling only the directly cited entry does not establish transitive provenance.

**Suggested fix:** Generated entries must inherit the minimum trust of their influencing context, including recalled material and tool results. If precise lineage is intentionally out of scope, conservatively downgrade the entire Run after untrusted input and propagate that downgrade to its notes and maintenance jobs. Promotion must not erase the original provenance.

### CX-04 — Critical: The backup guarantee is false

**Location:** TD-14; M-6; `docs/research/data-store-requirements.md:124,152`.

There are two independent counterexamples.

**Blob failure [INFERENCE]:**

1. The database snapshot includes a reference to blob X.
2. The live system deletes that reference.
3. GC deletes X.
4. The subsequent blob copy cannot include X.

Immutability prevents overwriting X; it does not prevent deleting it. Therefore database-first copying is not “always consistent.”

**Workspace/journal failure [INFERENCE]:**

1. The database backup captures work before its journal-start record.
2. The live worker performs the action and changes the workspace.
3. The later workspace backup includes that change.
4. Restoration contains the changed workspace and queued work, but no journal record explaining the change.

The proposed journal reconciliation cannot inspect a record missing from the restored snapshot.

**Verified:** PostgreSQL’s [dump guarantee](https://www.postgresql.org/docs/18/backup-dump.html) covers a database snapshot. It does not extend that snapshot to a subsequently copied filesystem.

**Suggested fix:** Define a backup epoch and manifest, pin referenced blobs until backup completion, and establish a coordinated workspace checkpoint. Quiescing relevant writers is possible even when containers cannot take simultaneous snapshots. If online reconciliation replaces quiescence, specify the surviving operation log, checkpoint identifiers and recovery algorithm—including external effects after the recovery point.

### CX-05 — Major: A shared database does not make execution transferable

**Location:** `docs/adr/0009-concurrent-runs-and-shared-store.md:5–6`; `docs/design/technical-decisions.md` — TD-14; `deploy/docker/README.md` — service workspace volume.

**Failure scenario [INFERENCE]:** A Run generates files, installs local dependencies, or modifies a repository before its runtime dies. Another agent claims the Work item, reconstructs the Session, and attempts to continue in an empty or unrelated workspace. The Session records actions; it does not contain a recoverable filesystem image. Re-running completed tools to rebuild it conflicts with the journal’s recovery rules.

The replacement may also have different Extension code or provider configuration. A hash of YAML, prompts and tool definitions is not an executable deployment identity.

**Suggested fix:** Distinguish logical agent identity, runtime identity and compatible execution pool. Specify persistent workspace identity, attachment/checkpoint transfer, recovery placement and the executable image/tool version required by the Run. Otherwise limit recovery claims to restarts that retain the required workspace.

### CX-06 — Major: Park/resume and Session ordering have no coherent ownership protocol

**Location:** TD-13; `docs/architecture.md:75`; `docs/roadmap.md:9`; `GLOSSARY.md` — “Parked run.”

**Failure scenario [INFERENCE]:** A Run parks for approval. If its Session lock remains reserved, the answer Work item cannot acquire the lock using ordinary claim rules. If parking releases it, another Run may alter the Session before the old continuation resumes. If the original pgmq message merely stops heartbeating, it becomes eligible for crash recovery while still legitimately parked.

A lock also establishes mutual exclusion, not FIFO admission across three priority queues. A later high-priority Work item can acquire an idle Session before an earlier normal-priority item, contradicting the roadmap’s FIFO promise.

**Suggested fix:** Define atomic transitions for claim, park, answer, timeout, wake, cancel and completion. Parked work must leave ordinary visibility-timeout recovery. Reserve the Session for its continuation, or define explicit interleaving semantics. Resume/control messages need a designated path, while ordinary work should be admitted from eligible Session heads before global priority selection.

### CX-07 — Major: Deployment can change what an old approval authorizes

**Location:** `docs/architecture.md:66,75`; data requirements §7 — configuration snapshots.

**Failure scenario [INFERENCE]:** A human approves `publish(document_id=123)`. Before resumption, configuration changes the MCP server, target account or tool implementation. The argument hash remains identical, policy is rechecked under the new configuration, and the old approval is consumed for a materially different effect.

A similar problem occurs when the approved argument names a mutable script or file: hashing its path does not bind the reviewed contents.

**Suggested fix:** Bind approvals to the principal, canonical tool identity/version, destination/account, Effect class and relevant configuration and artifact versions. Define invalidation rules. “Continue under the new config with a note” is inappropriate when the change affects consent or pending execution semantics.

### CX-08 — Major: RLS is oversold and underspecified for sharing

**Location:** `docs/design/technical-decisions.md:53–59` — TD-9 through TD-11.

**Verified:** PostgreSQL evaluates policies against the context supplied to it. Its [custom-setting mechanism](https://www.postgresql.org/docs/18/runtime-config-custom.html) accepts application-defined settings, and its [RLS documentation](https://www.postgresql.org/docs/18/ddl-rowsecurity.html) does not make those settings independently authenticated.

**Failure scenario [INFERENCE]:** A service identity-binding bug sets `ao.agent_id` from the resource being requested rather than the authenticated principal. RLS faithfully returns that other agent’s rows. This is precisely a service bug causing a cross-agent leak, contradicting the absolute guarantee.

There is a second unresolved issue: a policy restricting rows to the caller’s `agent_id` rejects explicitly granted access to another agent’s Memory. Relaxing it without modelling ownership and scope permissions can instead authorize too much.

**Suggested fix:** Describe RLS as protection against particular query mistakes, not all service bugs. Define immutable principal binding, ownership versus sharing, permission checks for linked resources, and database policy coverage for read/write/promote operations. Include cross-agent references and grants in the authorization model.

### CX-09 — Major: The pgmq schema does not implement the stated tenancy schema

**Location:** TD-9, TD-11 and TD-13; `docs/adr/0012-data-engine-postgres-pgvector-pgmq.md:3`.

**Verified:** The inspected [pgmq SQL](https://github.com/pgmq/pgmq/blob/main/pgmq-extension/sql/pgmq.sql) creates queue and archive tables containing message IDs, visibility metadata, message JSON and headers—not the promised `agent_id` column. Its archive operation explicitly transfers its known columns. Its functions run with invoker privileges.

**Failure scenario [INFERENCE]:** The service uses the fixed shared queues without additional queue-table RLS and loses its promised second isolation layer. Alternatively, an implementation adds a required tenancy column without compatible defaults/generated values and breaks sends or archival. Applying isolation only to the Harness’s Work-item table leaves payloads in queue/archive tables outside it.

**Suggested fix:** Specify the exact compatible pgmq adaptation: tenant representation, defaults or generated columns, policies, column privileges, archive behavior, metadata access and administrative operations. Pin the pgmq version and include upgrade conformance for this adaptation. “Plain SQL” removes packaging friction; it does not resolve tenancy integration.

### CX-10 — Major: Budget reservations omit the financially dangerous states

**Location:** `docs/adr/0009-concurrent-runs-and-shared-store.md:5`; `docs/research/data-store-requirements.md` — §6; ADR-0004.

**Failure scenario [INFERENCE]:** A provider accepts and bills a request, but the runtime loses its stream before recording usage. The Run crashes, its reservation is released or expires, and recovery issues another request. The ledger understates actual expenditure. Repeating this during an outage defeats the daily cap even if every successful call is recorded atomically.

**Verified:** The official Anthropic SDK currently defines [two automatic retries](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_constants.py). Adopting SDK retries without an explicit accounting policy creates more network attempts than the Harness’s logical “call.”

**Suggested fix:** Define durable reservation/attempt records before transmission; reserve a conservative charge bound including output, thinking and applicable cache pricing. Specify retry ownership, uncertain charges, cancellation, takeover, settlement and midnight boundaries. Unknown provider spend must not simply become available money. Apply the same rules to embeddings, extraction, compaction and evaluators.

### CX-11 — Major: Deletion lacks anti-resurrection semantics and a complete inventory

**Location:** ADR-0011 — “Scope, trust and deletion”; TD-5; M-5; data requirements §§5, 7 and 9.

**Failure scenario [INFERENCE]:** `forget` removes a Fact but retains the Session that produced it. A later rebuild extracts the Fact again. A maintenance job already holding deleted content may also attempt to write it after deletion, and restoring a pre-deletion backup reintroduces it unless erasure decisions survive separately.

The specified cascade names memory records and sources, but other records can contain the same information: Objective progress, Outcomes, outbox payloads, human answers, configuration snapshots and telemetry. Objectives are explicitly “never deleted.”

**Suggested fix:** Define tombstones and source/scope deletion epochs; check them when maintenance results commit. Drain or invalidate in-flight work and specify the treatment of active model contexts. Replay erasures before reopening a restored system. Enumerate every data class and distinguish “forget derived knowledge” from “erase source content.”

Physical blob deletion also cannot commit atomically with a PostgreSQL transaction. Revoke access transactionally, then perform recoverable physical GC.

### CX-12 — Major: Blob retention and permanent evidence currently contradict each other

**Location:** ADR-0011 — “Evidence”; TD-14; `docs/research/data-store-requirements.md:123,142`.

The Session permanently references large tool-result blobs. TD-14 permits GC only after **nothing** references a blob, while the retention policy says blobs expire after ninety days unless Memory cites them.

**Failure scenario [INFERENCE]:** If Session references count, almost every referenced tool-result blob survives indefinitely and the storage-growth mitigation fails. If they do not count, Sessions acquire unavailable evidence. Later extraction cannot reconstruct a Fact that the original selective extraction missed.

**Suggested fix:** Introduce distinct reference and pin semantics. Define which source text must survive, which artifacts may expire, how expired evidence appears in Session reads/exports, and whether pending extraction pins it. Qualify “rebuildable from evidence” to match the actual retained content.

### CX-13 — Major: Search isolation and bounded latency are asserted, not designed

**Location:** `docs/design/technical-decisions.md:72–79` — TD-15; data requirements §9 and “Scale and topology.”

**Verified:** The [pgvector 0.8.7 documentation](https://github.com/pgvector/pgvector/tree/v0.8.7#filtering) explicitly says approximate-index filtering occurs **after** scanning the index. Selective filters can return too few results; iterative scans improve coverage by scanning more. Merely putting a scope predicate into SQL does not make candidate generation scope-local.

**Failure scenario [INFERENCE]:** A narrow authorized scope occupies a small fraction of an agent’s HNSW index. Recall either misses relevant memories or scans increasingly large portions of the index. Agent partitioning does not solve this within one large agent, and it cannot guarantee CPU, I/O or memory isolation on the shared server.

Depth two is also not a graph work bound: one high-degree Entity can produce a huge join.

At the stated upper illustrative rate—twenty Facts per Run and 10,000 Runs/day—the system adds 200,000 Facts/day. It reaches the research report’s problematic 164,000-memory bank size in less than one day. That does not prove identical performance, but per-agent partitioning plainly does not answer the cited single-bank evidence.

**Suggested fix:** Specify partition granularity, ANN filtering/iteration limits, exact-search fallback, query-time model selection, candidate limits per arm, graph fan-out caps, timeouts and admission limits. State latency percentiles and supported dataset sizes. The documented mixed-dimension expression-index approach is valid; the claimed isolation and capacity guarantees are not established.

### CX-14 — Major: The stated aging rule does not prevent starvation

**Location:** `docs/design/technical-decisions.md:65` — TD-13.

**Failure scenario [INFERENCE]:** High-priority work arrives continuously. An old low-priority item is treated as normal priority after ten minutes, but strict priority still always selects high work. The item waits forever. A single producer can also monopolize the fleet’s shared high-priority queue without a tenant-service policy.

**Suggested fix:** Specify repeated promotion or deadline-based selection with a real waiting-time bound, combined with per-agent/source fair sharing. Reserve intake and execution capacity for approvals, cancellation and recovery controls. Add oldest-ready age, starvation, deferral and per-tenant service metrics; queue depth alone will not reveal this failure.

### CX-15 — Major: The migration model is incompatible with safe fleet evolution

**Location:** TD-4; data requirements R16; ADR-0013 — “Considered Options.”

**Failure scenario [INFERENCE]:** A new service version migrates the shared database. Old instances do not have a compatible schema anymore; restarting them is refused, while already-running old instances have no documented transition behavior. A failed rollout cannot recover merely by redeploying the previous image because migrations are forward-only.

**Verified:** PostgreSQL states that [`CREATE INDEX CONCURRENTLY` cannot run inside a transaction block](https://www.postgresql.org/docs/18/sql-createindex.html#SQL-CREATEINDEX-CONCURRENTLY). A runner requiring every migration to be transactional cannot perform ordinary online index evolution without a separate mechanism.

**Suggested fix:** Establish supported schema/API compatibility windows, expand/contract migrations and separate online DDL jobs. Define old-instance draining, interrupted-migration recovery, rollback versus restore, and a tested fleet rollout sequence. Application migrations also need a deployment owner and privilege model rather than an unexplained directory that runs after engine migrations.

### CX-16 — Major: Memory complexity is committed before its consumer-visible advantage is established

**Location:** ADR-0011 — “Read path,” “Cost and quality” and “Considered Options”; TD-18; roadmap M5 and final paragraph.

The research recommends measuring raw-log/keyword baselines before advanced memory and explicitly warns that extracted summaries lose details. The settled architecture nevertheless commits to extraction, entity resolution, temporal data, consolidation, embeddings and four-way retrieval together.

**Failure scenario [INFERENCE]:** A quiet operational Run encounters a useful identifier or a changed parameter but makes no `remember` call. TD-18 suppresses extraction. Later `recall` searches derived memory, while Session full-text search is only a “should” and no raw-history search tool is committed. The retained evidence exists but is not reachable through the specified agent-facing retrieval path.

**Suggested fix:** Make bounded raw-evidence search and source expansion part of the baseline. Define an evaluation gate using tool-heavy Sessions, quiet Runs, contradiction, abstention, adversarial writes and deletion—not conversational QA alone. Compare quality and total lifecycle cost before enabling each retrieval/consolidation layer.

`ao memory-bench` is planned, so memory evaluation is not absent. The defect is that it is not a decision gate, while broader real-model behavioral evaluation is unscheduled. Deterministic faux-provider tests cannot establish resistance to prompt injection or the quality of lossy extraction.

### CX-17 — Major: Default telemetry creates an uncontrolled second sensitive-data store

**Location:** `docs/architecture.md` — “Observability” and telemetry YAML; TD-20; ADR-0008.

**Verified:** Current [GenAI conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md#capturing-instructions-inputs-and-outputs) explicitly recommend not capturing instructions, inputs or outputs by default and require explicit opt-in for content capture. The design’s default is the opposite.

**Failure scenario [INFERENCE]:** A legitimate tool reads a private document. Content capture exports it through OTLP to a backend with different access controls and retention. Deleting the Session and Memory does not delete that copy. Secret scrubbing does not remove ordinary confidential prose, arbitrary personal information or all transformed secrets.

Capturing full model inputs repeatedly can also multiply storage substantially as the same history is emitted on successive calls.

**Suggested fix:** Default content capture off. Define approved exporters, redaction boundaries, size limits, sampling and retention. Treat content-bearing telemetry as sensitive storage with explicit access/deletion semantics, or export references into the governed data layer. Retain bounded operational metrics even when content is disabled.

## 4. Internal contradictions

1. **Deny-by-default versus implicit ownership grants.** ADR-0013 says runtimes receive no permissions until granted; TD-9 agrees. M-1 says an agent with no grants entry can access its own Sessions, Memory and queues. Choose explicit provisioning or documented implicit grants.

2. **No agent internet “by any means” versus network-capable tools.** ADR-0008 makes the absolute claim, then permits network-capable Python Extension tools and Harness access to configured MCP servers. The actual invariant is narrower: specified subprocesses are offline. MCP and Extension capability policy must carry the remaining restrictions.

3. **Independent credential boundary versus unrestricted in-process Extensions.** ADR-0013 describes a zero-trust runtime boundary, but trusted Application code shares the Harness process and its provider/bootstrap credentials. This is acceptable only if “zero trust” explicitly excludes Extensions and their dependencies; the current language obscures that trust assumption.

4. **Permanent references versus ninety-day blob expiry.** TD-14’s no-reference GC rule and the permanent Session log conflict with ADR-0011’s expiry rule. See CX-12.

5. **Atomic deletion versus external blob storage and model rebuilds.** Data requirements §9 requires a single-step cascade including blobs and reconstruction; the chosen filesystem store and model-free data service cannot perform all those operations in one PostgreSQL transaction. See CX-11.

6. **Exactly unchanged deployment portability versus undeclared Kubernetes prerequisites.** ADR-0012/0013 say the shape maps directly to CloudNativePG. Its [official image-volume mechanism](https://cloudnative-pg.io/docs/current/imagevolume_extensions/) also requires compatible Kubernetes/runtime support and matching PostgreSQL major version, distribution and architecture. These are deployment prerequisites, not automatic consequences of using Postgres.

7. **FIFO per Session versus priority-first claims plus a lock.** Roadmap M2 promises FIFO; TD-13 specifies exclusion but no cross-queue Session-head ordering. See CX-06.

8. **Always-on evolution versus exact schema equality.** ADR-0013 rejects direct database clients partly to avoid upgrading every agent together, while TD-4 provides no compatibility interval for the shared service/schema and TD-1 couples contract models to the same distribution. See CX-15.

9. **“No visible behavior changes” versus TD-18.** The technical-decisions introduction classifies these as implementation details. Suppressing retention for `nothing_to_report` Runs changes what the agent can later remember; that is observable behavior.

10. **Research recommendations versus the settled memory scope.** `hindsight-reference.md` recommends staged retrieval, rejecting the graph arm for v1, and evaluation before consolidation. ADR-0011 commits all of them together. This is a deliberate departure, not necessarily an error, but no workload evidence justifies it.

11. **CX-18 — Minor: obsolete CloudNativePG rationale.** TD-2 and M-7 say pgvector for PostgreSQL 19 is unavailable. The project’s own [issue #11980](https://github.com/cloudnative-pg/cloudnative-pg/issues/11980) was closed with published PostgreSQL 19 images on November 23. Pinning 18 can remain correct; this factual rationale is wrong.

12. **CX-19 — Minor: short-lived token rationale omits the long-lived issuer credential.** ADR-0014 rejects indefinitely valid leaked keys, but TD-8’s default static bootstrap secret can mint tokens until revoked. Fifteen-minute JWTs limit theft of an access token, not theft of that bootstrap credential. Document and operate both lifecycles separately.

The vision’s explicitly superseded Pi dependency and three-layer structure are **not** counted as contradictions. Likewise, TD-19 and M-7 explicitly settle `reflect` as an internal loop before Sub-runs; that staging is coherent.

## 5. What I could not verify

- **Implementation behavior:** no implementation exists for the reviewed protocols. Sandbox escape resistance, authorization, crash recovery and atomicity require executable code and adversarial integration tests.
- **Capacity:** no query plans, physical schemas, workload traces or hardware budgets establish the latency and scale targets. Hindsight’s vendor measurements are risk evidence, not a benchmark of this design.
- **Pinned dependency behavior:** the documents do not identify the pgmq pin or GenAI semantic-convention version. I checked published/current sources and pgvector 0.8.7 where relevant; exact pinned compatibility remains uncheckable.
- **Memory quality:** no representative replay corpus or measured baseline supports the selected architecture. Existing research reports do not establish quality on this Harness’s workload.
- **Application tool safety:** Extension implementations, MCP servers, Effect-class declarations and downstream idempotency contracts are unspecified.
- **Operational recovery:** there is no backup manifest, restore procedure, RPO/RTO, deployment compatibility matrix or erasure-replay mechanism to inspect.
- **Legal erasure compliance:** no legal determination is made here. The deletion findings concern the design’s own engineering promises.