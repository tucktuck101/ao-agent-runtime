# 1. Verdict

**Not ready for implementation as a closed design.** The integration contains executable contradictions, an approval-enforcement hole, and recovery and erasure protocols that do not compose.

**M1 is not buildable against one unambiguous specification:** its exit requires webhook delivery and signed Results that companion documents place in later milestones. Implementers must either pull those mechanisms forward or violate M1.

Several decisions are correct and should remain:

- Effect credentials and authoritative approval enforcement belong outside the Harness.
- Incarnation ownership avoids unnecessary lease expiry inside a single-process agent.
- Terminal state, Result and outbox creation belong in one transaction.
- Unknown model spend remains charged until evidence corrects it.
- Metadata-default telemetry and workload-based Memory gates are appropriate.

The six-document split is reasonable; their duplicated contracts are not consistently integrated. The platform also contains removable complexity, particularly two layers of connection pooling and the custom search subsystem.

**Evidence:** The current authoritative documents, ADRs, repository instructions, deployment/application READMEs, requirements and review history were read. Repository contents confirm scaffolding rather than implementation. External facts used below were checked against linked primary sources. **Failure scenarios are [INFERENCE]**, not observed runtime failures. No files were changed; no builds or tests were run.

# 2. Findings table

| ID | Severity | Area | Claim attacked — location | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX3-01** | **Critical** | Approval enforcement | Different arguments cannot use an approval — `docs/design/trust-and-egress.md` §0.5, §3.2, §3.6, §6.2 | An approved API/MCP effect authorizes a destination and operation pattern, but an adversarial caller changes the actual message/body while retaining those constraints. | Bind authorization to the canonical outbound operation, including body/arguments, derived from the approved stored entry. |
| **CX3-02** | **Major** | Callback policy | First-match sink rules; callbacks always pass — `trust-and-egress.md` §2.5, §2.7 | A callback POST with empty `auto_effects` matches rule 5 before reaching callback exemption rule 9 and requires approval. | Evaluate authenticated outbox-delivery authorization before ordinary tool-effect rules. |
| **CX3-03** | **Major** | Provider limiter | Whole-request debits fit five-second buckets — `docs/design/operations.md` §1.15.2–§1.15.5 | The example output bucket holds 7,500 tokens, but a normal request debits 8,192. It can never fit and blocks the queue head. | Define oversized-request handling and validate capacities against admissible requests; avoid an impossible whole-output reservation. |
| **CX3-04** | **Major** | M1 dependencies | M1 receives a signed webhook — `docs/roadmap.md` “M1”; versus `data-platform.md` §10.3 and roadmap M2/M3 | The conforming M1 platform has no delivery worker; the spec explicitly substitutes GET, contrary to M1’s exit. Attestation delivery is similarly staged inconsistently. | Put the minimal terminal transaction, outbox, deliverer and required signing in M1; distinguish later hardening. |
| **CX3-05** | **Major** | Orchestrator recovery | Pattern A is restart-safe/stateless — `orchestration-and-operators.md` §7.3, §7.5 | Router records a dedup key, answers 200, then crashes before submitting the next step. Redelivery is discarded as a duplicate. | Use a durable inbox with pending/processed state; resume unfinished processing and make next-step submission idempotent. |
| **CX3-06** | **Major** | Runner cleanup | UID sweep always kills tools after disconnect — `execution.md` §1.3, §1.6; test S5 | Hostile tools fill `pids.max`; the supervisor cannot fork the helper required to kill them. | Make termination independent of allocating another process, or reserve protected cleanup capacity. |
| **CX3-07** | **Major** | Erasure races | In-flight generations and later effects honor deletion — `memory.md` MEM-9.3; `execution.md` §3.4; `trust-and-egress.md` §5.6 | A Run retains erased content in an outstanding model call, then commits a new Result or performs an effect after erasure. | Invalidate affected Runs server-side and enforce deletion barriers atomically on subsequent writes and sink authorization. |
| **CX3-08** | **Major** | Erasure completeness | Subject sweep supplies complete coverage — `memory.md` MEM-9.4 versus MEM-2.5–MEM-2.7; `data-platform.md` §6.6 | A subject occurs only in the unindexed middle of a retained tool-result blob. BM25 sweep finds nothing and erasure reports completion. | Give erasure a complete streaming scan, independent of interactive indexing, ranking and thaw limits. |
| **CX3-09** | **Major** | Signed Results | Results never change, but erasure changes replayed content — `orchestration-and-operators.md` R6, §3.7, §6.1–§6.2; platform test P23 | Redacting `fields` or `summary` makes the retained attestation’s digests wrong; downstream intake rejects the replay. Required fields may also become schema-invalid. | Define a signed redacted/tombstoned representation and its verification and replay semantics. |
| **CX3-10** | **Major** | MCP isolation | Shared long-lived host versus per-Run isolation — `execution.md` §1.8; `trust-and-egress.md` §5.2, §6.3 | Concurrent Runs share one host network identity and UID; the broker cannot attribute server requests uniquely, and one UID sweep kills every Run’s server process. | Lease a host exclusively to one Run, or provide isolated per-Run host slots and bindings. |
| **CX3-11** | **Major** | Restart recovery | Recovery appends repair entries before claiming — `execution.md` §5.1, §5.4 versus §3.4 | Repair appends fail the write guard: the item is resumable and has no owning incarnation, rather than running/cancelling under a current claim. | Define a fenced recovery operation or recovery claim before repair writes. |
| **CX3-12** | **Major** | Cross-database lineage | Envelope and control lineage index are stored “in the same step” — `data-platform.md` §6.3; §4.5 | Crash or concurrent erasure between the two database commits leaves an accepted downstream copy missing from the lineage cascade. | Specify an idempotent cross-database protocol with durable publication and an erasure/intake barrier. |
| **CX3-13** | **Major** | Restore reconciliation | Clients resume from a gap-free `result_seq` cursor — `orchestration-and-operators.md` §3.5, §4.6; `data-platform.md` §5.6 | Restore rewinds the counter below the orchestrator’s saved cursor. Synthesized and new Results reuse lower sequence values and disappear from catch-up. | Include a recovery generation in cursors, or preserve a monotonic high-water mark outside the restored database. |
| **CX3-14** | **Major** | Memory capacity | Active Facts are capped at 250,000 — `memory.md` MEM-6 | At the stated 10,000 Facts/day, day 26 exceeds the cap while all Facts remain protected by the 30-day exclusion. Observation/Objective exclusions can defeat it indefinitely. | Bound protected populations and define an explicit overflow policy that can actually enforce the cap. |
| **CX3-15** | **Minor** | n8n example | Router verifies `ao-body-signature` — `orchestration-and-operators.md` §7.5; example `grants.yaml` §8.3 | The supplied callback sets `compat_body_signature: false`, so the router verifies a header that is not emitted. | Enable the compatibility signature for this example or verify Standard Webhooks directly. |
| **CX3-16** | **Minor** | Forget semantics | Lower-trust forget becomes a proposal — `trust-and-egress.md` §7.5, T14; versus `memory.md` MEM-8.2, MEM-9.2 | One implementation queues an operator proposal; another denies it and creates none. T14 cannot pass against the Memory specification. | Choose one visible behavior and align endpoint, schema and test. |
| **CX3-17** | **Minor** | Integrated contracts | Operator-only custody and redaction exceptions — `operations.md` §5.2; `technical-decisions.md` TD-9/TD-12; `adr/0012` | Following retained examples injects an MCP token; following the index permits agent promotion or prohibits entry redaction/Application-migration removal. | Remove the retired contracts and make the index/examples accurately point to the owning specs. |

# 3. Simplifications table

These are recommendations, not edits. Behavior-changing choices require maintainer escalation under the review brief.

| ID | Rating | What to remove or merge — location | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX3-S1** | **Simplify-High** | Remove PgBouncer initially and its second pooling/configuration layer — `data-platform.md` §1.5, §2.1; TD-24 | One data-service process can enforce per-agent connection allocations using the already-specified bounded psycopg pools, database roles and aggregate admission. | Connection budgeting moves entirely into that process; future replicas require reconsideration. | Add the pooler and connection configuration later; no domain schema or client-contract change. |
| **CX3-S2** | **Simplify-High** | Replace bespoke BM25 scoring/statistics/folding machinery with packaged `pg_textsearch`, using one derived search corpus rather than separately scored monthly indexes — `memory.md` MEM-2 | BM25, scope-filtered authorized retrieval, deletion and raw-history search remain; archives can populate the same projection during thaw. | Extension packaging/preload and upgrade ownership; filtered-search latency must pass the existing gates. | Rebuild a derived index from retained evidence; the agent-facing search contract need not change. |
| **CX3-S3** | **Simplify-Medium** | Collapse the eight independently swappable engine ports and entry-point registration — `adr/0012:5`; TD-5 | One transactional PostgreSQL implementation still supplies atomic domain operations. Keep the HTTP client seam, derived retrieval seam and real BlobStore variation. | Less hypothetical backend replaceability. | Introduce an interface when a second implementation exists; internal refactoring, not a public migration. |
| **CX3-S4** | **Simplify-Medium** | Run the delivery loop as a module in the broker process — `data-platform.md` §1.1, §3.5 | Durable outbox delivery while the Harness is down; no database credentials; only allowlisted outbound traffic. | Delivery load shares a failure/resource domain with broker traffic. Use bounded, separately scheduled work. | Split the module into its own executable/container and internal credential later. |
| **CX3-S5** | **Simplify-Medium** | Ship only the already-supported `B=0` mode; remove borrowed-slot machinery — `execution.md` §4.5, §7 | Controls still bypass execution slots; resumptions retain priority at the next free ordinary slot; the configured concurrency bound remains. | Resumption may wait for an existing Run to finish. | Add the optional slot class and deployment generation later. At the target this initially saves 20 containers/networks. |
| **CX3-S6** | **Simplify-Medium** | Support Pattern A first; defer Pattern B, dynamic callback URLs and reattachment machinery — `orchestration-and-operators.md` §4.1, §7.4 | The stated factory workflow and n8n-driven M1 already use Pattern A, with fixed callbacks and correlation IDs. | Linear workflows cannot use the convenience of a waiting execution. | Add an optional callback form and examples later; existing fixed callbacks remain unchanged. |
| **CX3-S7** | **Simplify-Low** | Remove applied-amendment tables and repeated historical “findings closed” narratives from authoritative specs | Current requirements, protocol definitions and review traceability remain; history already has its own documents. | Readers must follow history links for rationale. | Restore documentation from version control. |

# 4. Detailed Critical/Major findings and Simplify-High items

## CX3-01 — Critical: Approval hashes do not bind generic outbound effects

**Location:** `trust-and-egress.md` §0.5, §3.2, §3.6, §6.2.

The approval records the hash of the stored tool arguments. The broker, however, enforces a permit containing destination, verbs and declaration-derived constraints. The document demonstrates an exact binding for **git ref and commit**, but its MCP example authorizes an HTTP POST matching an issues-path pattern without binding the request body.

**Scenario [INFERENCE]:**

1. An operator approves a tool call to create an issue with reviewed text.
2. Journal start consumes that approval and creates its permit.
3. A compromised Harness or MCP server sends different text under the authorized POST/path.
4. Destination, verb, epoch and permit-use checks pass.

Passing the actual request digest to `authorize` does not solve this unless an independently derived **expected** digest is compared with it. No such binding is specified.

**Fix:** Derive the exact outbound operation from the approved stored entry, or define adapter-specific bindings covering every effect-bearing field. Reject approval-backed tools whose translation cannot be verified. Test changed bodies and JSON-RPC arguments, not only changed git refs.

## CX3-02 — Major: Callback exemptions are unreachable

**Location:** `trust-and-egress.md` §2.5, rules 4–9; §2.7.

The table explicitly says **first match wins**. A registered callback’s POST is external, on-list and normally uncovered by `auto_effects`. It therefore reaches rule 5 and asks before rule 9 can authorize it.

This contradicts the central guarantee that machine Results always reach the orchestrator without an approval.

**Fix:** Recognize delivery-worker requests against their authoritative outbox row first. Apply the callback exemption only to that authenticated delivery, not arbitrary tool traffic to the same URL.

## CX3-03 — Major: Normal limiter requests can never be admitted

**Location:** `operations.md` §1.15.2–§1.15.5.

The supplied configuration has `otpm: 90000` and `burst_seconds: 5`. Its bucket capacity is:

\[
90{,}000 \times 5/60 = 7{,}500\text{ tokens}.
\]

The protocol initially debits `requested_max_tokens`; the default request is 8,192. Refilling cannot make a 7,500-capacity bucket cover 8,192. The first-call input bound can similarly exceed the example 37,500-token input bucket.

Because blocked heads are not skipped, this becomes account-wide head-of-line blocking until timeout, not merely conservative throttling.

**Verified:** Anthropic’s [rate-limit documentation](https://platform.claude.com/docs/en/api/rate-limits) also states that OTPM counts generated output in real time; `max_tokens` does not determine its rate-limit accounting.

**Fix:** Specify admission for requests larger than burst capacity. A pacing/debt design or streaming output accounting can avoid this mismatch; at minimum, reject impossible configurations rather than repeatedly timing out legitimate work.

## CX3-04 — Major: M1’s exit and its dependency placement disagree

**Location:** roadmap “M1”; roadmap M2/M3; `data-platform.md` §10.3.

M1 requires a signed webhook and the “real contract.” The platform spec instead says the delivery worker arrives in M2 and the walking skeleton uses GET until then. The roadmap places signed provenance in M3, although the Result contract requires an attestation.

There is no conforming implementation that follows both descriptions.

**Fix:** M1 needs a minimal real terminal transaction, durable outbox, delivery loop and required signing. Later milestones can add concurrency, recovery depth, additional delivery behavior and richer exposure tracking. Do not substitute a temporary Harness-side sender: that changes the security boundary M1 is supposed to exercise.

## CX3-05 — Major: Deduplication suppresses unfinished router work

**Location:** `orchestration-and-operators.md` §7.3, §7.5.

The example orders its nodes as durable dedup insert → HTTP 200 → branch → next-step submission → processing acknowledgement.

**Scenario [INFERENCE]:** n8n dies after the insert and before the next-step submission. Missing acknowledgement causes redelivery, but the permanent dedup key causes that event to be skipped. The result is stored, yet the factory chain never advances.

Correlation IDs make repeated next-step submissions safe; they do not themselves ensure an unfinished submission is retried.

**Fix:** Store pending/processed inbox state and resume pending entries after restart. Mark processing complete only after durable next-step submission. Dedup keys also need the agent namespace because correlation IDs are unique **within an agent**, while the router serves several agents.

## CX3-06 — Major: PID exhaustion disables the cleanup mechanism

**Location:** `execution.md` §1.3, §1.6; S5.

The UID sweep starts by forking a helper. Tool processes and the supervisor share the container’s PID limit.

**Verified:** The Linux [PID controller documentation](https://docs.kernel.org/admin-guide/cgroup-v1/pids.html) states that `fork`/`clone` fail with `EAGAIN` when the cgroup limit would be exceeded.

**Scenario [INFERENCE]:** A tool fills the remaining task slots and keeps those processes alive. The Harness disconnects. The supervisor cannot create the helper that must perform `kill(-1, SIGKILL)`, so tools outlive their controlling connection.

**Fix:** Select a termination mechanism that requires no new task allocation, or isolate tool task limits below protected supervisor capacity. S5 must include a completely full PID cgroup.

## CX3-07 — Major: Erasure has no complete in-flight barrier

**Location:** `memory.md` MEM-9.3; `execution.md` §3.4; `trust-and-egress.md` §5.6.

Memory delegates stopping/resetting affected Runs to Execution. Execution defines no corresponding retraction transition. The Memory effect check is optional (“may call”) and is a separate request; the broker’s authoritative transaction does not include it.

**Scenario [INFERENCE]:** A model call reads a private Fact. Erasure removes that Fact while generation continues. Its response then becomes a new Result and callback. The ordinary epoch guard still passes because Work-item ownership did not change.

**Fix:** Maintain the affected read set server-side, invalidate intersecting generations, and serialize deletion against later Result writes and sink authorization. A separate check immediately before execution still leaves a check/use race.

## CX3-08 — Major: Ranked search is not a complete deletion sweep

**Location:** `memory.md` MEM-9.4 versus MEM-2.5–MEM-2.7; `data-platform.md` §6.6.

The sweep uses BM25 over indexed content. That index deliberately omits most large tool results and arguments, reasoning blocks and other content, and interactive search has candidate and archive-thaw bounds.

**Scenario [INFERENCE]:** A person’s name appears only in the middle of a retained tool-result blob and was never extracted into a Fact or entity. Neither entity lookup nor indexed BM25 can find it. The bytes remain inside the claimed erasure boundary.

**Fix:** Keep interactive retrieval bounded, but make deletion’s sweep enumerate and scan the complete retained inventory. Report incomplete scanning explicitly; do not declare erasure complete from a ranked top-k result.

## CX3-09 — Major: Erasure invalidates the signed Result contract

**Location:** `orchestration-and-operators.md` R6, §3.7, §6.1–§6.2; platform P23.

The Result is immutable and its attestation hashes `fields` and `summary`. Erasure changes those fields, and replay renders the changed row. Downstream verification must then reject it with `attestation-mismatch`. Removing a required property also violates the Result’s declared field schema.

**Fix:** Define erasure as a first-class wire state: for example, retain the identity but serve a separately signed redaction/tombstone representation. Specify how receivers deduplicate it, verify it and stop using the earlier Result. Do not silently mutate a payload while retaining its old attestation.

## CX3-10 — Major: MCP host lifetime, isolation and attribution conflict

**Location:** `execution.md` §1.8; `trust-and-egress.md` §5.2, §6.3.

Execution specifies one long-lived host shared by concurrent Runs. Trust specifies fresh per-Run server processes by default. The broker identifies that host by its single network, while the supervisor’s UID sweep operates across the container.

**Scenario [INFERENCE]:** Runs A and B simultaneously use one declared server. Their outgoing requests have the same host identity. A teardown sweeps both processes; alternatively, shared server state crosses the very Run boundary the default claims to isolate.

**Fix:** A simple solution is exclusive host leasing: one Run owns a server host at a time. If parallelism is required, use separately bound host slots. Do not claim per-Run attribution from a shared network identity.

## CX3-11 — Major: Recovery repair cannot pass the write guard

**Location:** `execution.md` §5.1, §5.4 versus §3.4.

Registration revokes the previous owner and puts interrupted items into `resumable`. Recovery then appends interrupted tool results and a recovery marker **before** claiming. The write guard accepts only a current owner in `running` or `cancelling`.

**Fix:** Define an explicit recovery domain operation authorized under the new incarnation and current epoch, or claim recovery ownership before repair. Its permissions should allow narrowly defined repair entries without enabling ordinary execution prematurely.

## CX3-12 — Major: Cross-database lineage needs a protocol, not a “step”

**Location:** `data-platform.md` §4.5, §6.3.

The envelope resides in an agent database; `lineage_refs` resides in `ao_control`. PostgreSQL [connections cannot access multiple databases](https://www.postgresql.org/docs/18/manage-ag-overview.html). The spec itself uses separate `AgentTx` operations.

**Scenario [INFERENCE]:** Agent B’s imported content commits, then the process dies before its control-index row commits. Erasure follows the control index and misses B. Writing the index first merely changes the race: erasure can process the reference before B’s content becomes visible.

The ledger contains useful recovery material, but no normal-operation publication/reconciliation barrier closes this race.

**Fix:** Specify durable, idempotent publication from the agent transaction and coordinate intake against erasures of its incoming lineage. Completion of an erasure must account for pending publications.

## CX3-13 — Major: Restore rewinds reconciliation cursors

**Location:** `orchestration-and-operators.md` §3.5, §4.6; `data-platform.md` §5.6.

**Scenario [INFERENCE]:** The orchestrator has consumed sequence 1,000. Restore returns the database counter to 800. Synthesized lost-operation Results and new work receive values beginning at 801. `GET …?after=1000` misses them until the counter eventually passes 1,000.

The recovery report does not change the documented normal cursor semantics.

**Fix:** Make cursors recovery-generation-aware and reject stale generations with an explicit reconciliation response, or restore the sequence above an independently surviving high-water mark.

## CX3-14 — Major: The active-Fact cap is unenforceable at the documented rate

**Location:** `memory.md` MEM-6.

The spec’s own upper estimate is 10,000 Facts/day. All Facts learned during the previous 30 days are exempt from archival. Consequently, the system can hold 300,000 protected Facts before any become eligible, exceeding its 250,000 sizing cap. References from active Observations or Objectives can protect additional populations indefinitely.

**Fix:** Treat recency and references as ranking preferences rather than unconditional exemptions, or bound the exempt sets separately. Define the no-eligible-candidate outcome explicitly.

## CX3-S1 — Simplify-High: Remove the second connection pool

**Location:** `data-platform.md` §1.5, §2.1; TD-3/TD-24.

There is exactly one serving data-service process. It already owns bounded psycopg pools per agent, with maximum size equal to the proposed PgBouncer allocation.

Using direct pools preserves the same maximum server-connection arithmetic: 120 agent connections, four control connections and the separately budgeted direct/reserved connections. [Psycopg documents](https://www.psycopg.org/psycopg3/docs/advanced/pool.html) bounded pools and queued acquisition; [PgBouncer documents](https://www.pgbouncer.org/features.html) its additional transaction multiplexing and compatibility restrictions.

Removing PgBouncer eliminates another container, certificate, authentication configuration, provisioning step, compatibility matrix and reconnect procedure. Keep transactional domain operations and database-role isolation.

**Risk:** Future data-service replication needs a new aggregate allocation decision. That future need does not require operating a second pool today.

## CX3-S2 — Simplify-High: Do not maintain a search engine unnecessarily

**Location:** `memory.md` MEM-2; ADR-0012; TD-25.

The custom design owns scoring, corpus statistics, asynchronous folding, decrements, reconciliation, bounded candidate selection, exactness proofs and archived-statistics maintenance.

Its principal packaging rationale is narrower than the primary sources support:

- CloudNativePG explicitly supports [compatible third-party extension images](https://cloudnative-pg.io/docs/1.31/imagevolume_extensions/), not only its official catalog.
- [`pg_textsearch`](https://github.com/timescale/pg_textsearch) supplies BM25 and filtered queries.
- Its [packaging issue](https://github.com/timescale/pg_textsearch/issues/304) confirms PGDG publication; official CloudNativePG catalog inclusion remains separate.

Use a pinned compatible image and one derived search corpus per logical index, avoiding partition-local score comparison. Preserve authorization predicates, hydration checks, deletion handlers and the existing quality/latency gates.

**Risk:** This replaces owned algorithmic complexity with an extension dependency and upgrade/reindex obligations. It needs a focused spike, not an assumption that the extension automatically satisfies every latency and deletion property.

# 5. Internal contradictions

| Conflict | Locations | Consequence / resolution |
|---|---|---|
| Callback delivery always passes, but ordinary POST rules match first | Trust §2.5 versus §2.7 | **CX3-02:** reorder authenticated delivery handling. |
| M1 requires webhook delivery; platform says GET until M2 | Roadmap M1 versus platform §10.3 | **CX3-04:** identify the actual M1 subset explicitly. |
| Immutable, signed Results versus redaction on replay | Orchestration R6/§6 versus §3.7; P23 | **CX3-09:** define a signed redaction representation. |
| Shared long-lived MCP host versus per-Run isolation | Execution §1.8 versus Trust §6.3 | **CX3-10:** choose exclusive leasing or isolated host slots. |
| Recovery repairs precede claim; writes require a claim | Execution §5.4 versus §3.4 | **CX3-11:** add fenced recovery ownership. |
| Rejected forget versus queued forget proposal | Memory MEM-8.2/MEM-9.2 versus Trust §7.5/T14 | **CX3-16:** select one behavior. |
| Credential-free MCP hosting versus injected-token example | Operations §5.2 versus Trust §6.4 | **CX3-17:** replace the secret environment example with the broker endpoint/placeholder contract. |
| No agent promotion/Application migrations; index retains both | TD-9 and ADR-0012 versus Memory MEM-8.2 and Operations §2.8 | **CX3-17:** remove retired rights and migration language. |
| Audited entry redaction versus “entries are never updated” | Glossary “Session” versus TD-12 and requirements item 2 | **CX3-17:** carry the explicit redaction exception everywhere. |
| Design closure forbids unresolved pending markers, but one remains | Roadmap M0.5 criterion 2 versus Operations §6.8 | Remove the stale listener-split marker; the decision is already specified. |

# 6. What could not be verified

- **Runtime guarantees:** no implementation demonstrates isolation, fencing, approval binding, deletion barriers or restart behavior.
- **Capacity and latency:** the stated numbers remain arithmetic/proposals; no measured hardware/workload envelope was established.
- **M1 acceptance:** the executable scenario list required by M0.5 was not supplied by the reviewed roadmap.
- **Storage behavior:** Docker Desktop permissions, atomic snapshots, freeze behavior and checkpoint duration still require the named spikes.
- **Search replacement:** primary sources establish packaging feasibility, not that `pg_textsearch` passes this workload’s gates.
- **Memory effectiveness:** no factory replay results establish the marginal value of Stages A–D.
- **External integrations:** no executed n8n/Kestra workflow demonstrates the complete signing, processing-acknowledgement and restart protocol.
- **Legal compliance:** this review assesses engineering promises, not legal sufficiency.