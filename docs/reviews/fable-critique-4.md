# Round-4 review (FB4): always-on agent harness design

## 1. Verdict

**Not ready to close.** I found 0 Critical, 5 Major and 12 Minor faults, plus 2 Simplify-High items, so the brief's exit condition is not met.

Scope read in full: `GLOSSARY.md`, `architecture.md`, `roadmap.md`, the six specs, `technical-decisions.md`, `data-store-requirements.md`, the READMEs, `AGENTS.md`, the ledger, and ADRs 0007 and 0014–0020. ADRs 0002–0004, 0011 and 0012 were only grepped, not read.

What is sound, stated plainly:

- **Round-3 removals are mostly clean.** PgBouncer, the shared limiter, the `content` profile, lineage cascade, confidentiality labels, signed attestations, MCP, borrowed slots, tar export and the fleet Checkpoint survive only as history, negations or Later. Leftovers are listed in §5.
- **Core mechanisms hold as specified.** The epoch guard with `FOR SHARE`, the no-heartbeat incarnation model, the pre-forked reaper, the write-ahead effect trail, "blocked never auto-fails" and the erased Result form are internally consistent across documents.
- **The external facts I re-checked are right:**
  - Docker `gateway_mode=isolated` exists, needs an internal network, and arrived in Engine 28.
  - `pg_textsearch` supports PG 17–19, needs preload, has per-partition statistics, post-filters and `bm25_compact`.
  - pgvector 1.0.0 exists and PostgreSQL 19 was released on 2026-11-19.
  - Standard Webhooks matches the spec's use: signature form, `410`, 15–30 s timeout, about 20 KB payloads.

The Major faults sit in three of the new mechanisms (private areas, canonical-operation binding, timeline generation), in the M1 definition, and in one dangling dependency from the adapter and gateway removal (the Relay).

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB4-01 | Major | Private areas / parking | A parked Run "holds no area"; resume "lands in any free slot"; the marker tells the model (execution §2.4 l.326, §6.8 l.846). Git commits are exempt from snapshots because they are "immutable by construction" (trust §3.5) | Coder commits in `repos/main` on slot 0 and calls `git_push`, which asks by default. The park stashes scratch only. Resume lands on slot 2, or on slot 0 after another Run reset the clone. The approved `git push origin {commit}:…` has no such object: approval consumed, nothing pushed, and the retry parks again | Treat `commit` like `file_args`: snapshot a bounded git bundle into the stash at park and restore it at resume. Or require effect-tool inputs to live in scratch, enforced at declaration |
| FB4-02 | Major | Approval binding | The git canonical operation `{destination, repository, verb, updates}` is derived "from the `ref` and `commit` arguments"; "nothing … comes from the Harness or … the runner" (trust §3.10 l.544–548) | The declared `git_push` has only `commit` and `branch` and pushes to `origin` (trust §3.6 l.475). The approval view shows `arguments {remote, ref}` yet `operation.repository: acme/shop` and a `new_id` (orchestration §9.2 l.1053). `repository` is not derivable. If it is left out of the digest, an approved push can be retargeted to any `acme/*` repo by `git remote set-url` | Make `repository` and `commit` required arguments, use an explicit URL in `argv`, show the repo in the view, and align the two examples |
| FB4-03 | Major | Restore / cursors | Generation is the Postgres timeline, "monotonic across restores"; a timeline difference "means a restore happened" (data-platform §0.3, §5.3 l.538, §5.6 l.579; orchestration §4.6 l.596) | (a) Per-agent import is "a rewind of that agent" (§5.7 l.615) but leaves the cluster timeline unchanged, so a stale cursor is accepted and Results are skipped. (b) `pg_upgrade` resets the timeline to 1, so a major upgrade puts every agent into Recovery mode and wipes areas. (c) Generation values then repeat. Details in §4 | Generation = (timeline, per-agent epoch in `ao_control` bumped by import and restore); compare with `!=`; write the major-upgrade procedure; derive the timeline after a forced `CHECKPOINT` |
| FB4-04 | Major | Roadmap M1 | M1 scope and its ten acceptance scenarios are "buildable and testable" (roadmap l.38–57) | Scenario 3 tests ceilings, which are M3. Scenario 5 needs operator principals, tokens and the `admin` role, which are M4. The journal is M1 in execution §0 but M2 in the roadmap. Harness restart in M1 is undefined. Details in §4 | Move a minimal ceiling and one bootstrap admin principal into M1; state journal placement; define restart behaviour; list hidden M1 scope |
| FB4-05 | Major | Human-in-the-loop | M4 ships "the Slack Relay"; C24 is approved "through the Slack relay" (roadmap l.12, l.65; orchestration §9.3, C24) | The Relay has no image, owner, network or ingress. It needs the operator API, the intake listener and Slack. Invariant 3 and T12 make the operator listener unroutable from the orchestrator network, yet orchestration §1.2 expects n8n to relay | Specify the Relay as a platform component with its networks and Slack path, or take FB4-S02 |
| FB4-06 | Minor | Recovery claim | "Crash during recovery step 3: the next registration takes a new recovery claim" (execution §5.7 l.728) | The registration SQL re-claims only `state='running'` (§3.3 l.445). An item left `recovering` keeps the dead owner, so the guard refuses its repair writes. A crash caused by recovery itself has `n = 0`, is never counted, and loops while admission (step 4) never starts. Stash-on-block (§6.8) is also impossible from `recovering`: the guard allows only repair writes and `blocked` removes ownership | Re-claim `recovering` items at registration; count crashes during a solo recovery; allow the stash write kind in `recovering` or state that such items keep their slot |
| FB4-07 | Minor | Private areas / operability | An over-quota copy means the slot "is not selected … until an operator prunes or resets it" (execution §2.6 l.342); a restore "wipes and re-creates" areas (§5.5; data-platform §5.3 step 7) | Clones and caches only grow, so all S slots go `over_quota` at about the same time and the agent stops until S manual resets. No runner operation performs a reset or the restore wipe; the list in §1.4 has none, and "prune" has no tool | Add `area.reset{area_id}` to the protocol; add a per-area `on_over_quota: reset \| block`, defaulting to reset for caches |
| FB4-08 | Minor | Erasure | Workspace files are erased "found through the subject index and a complete scan" (data-platform §6.1 l.649; execution §10.3) | The scan (MEM-9.4 l.772) runs in the data service, which cannot read slot volumes, and `workspace_sweep` only deletes named paths. Nothing scans area files. A keyword sweep cannot see inside git packfiles or compressed caches, so a subject in clone history survives | FB4-S01 |
| FB4-09 | Minor | Audit integrity | Hash chains "make tampering detectable" on `egress_log` (trust §5.7 l.758) and `memory_decisions` (MEM-9.4 l.794) | Both tables are in the erasure cascade: rows are deleted and entity IDs cleared. After the first erasure either verification fails or the verifier tolerates edits, which removes the property. The one-year audit retention has the same effect | Chain only an immutable content-free projection, or take FB4-S06 |
| FB4-10 | Minor | Erasure fence | A fenced correlated item "ends `cancelled`" with "a `failed` Result with reason `erased_input`" (execution §3.4 l.486) | Orchestration §3.1 maps `cancelled` to status `cancelled` and has no `erased_input` reason (l.288), so the orchestrator contract cannot express it. Separately, erasure locks `memory_epoch` then `work_items`, while hydration takes them in the opposite order; the lock order is unspecified, so deadlocks are possible [INFERENCE] | Add the reason and choose one status; fix a global lock order |
| FB4-11 | Minor | Approval binding | The data service "asks the broker (internal derive call)" at approval-request time (trust §3.10) | With the broker down, no Human request can be created. Neither trust §5.10 nor execution §6.4/§6.5 says what the gated call returns | Add the failure row, or take FB4-S10 |
| FB4-12 | Minor | Git adapter | Unrecognised shapes are refused; a permit has `uses_max` 1 (trust §2.4 l.315, §3.6) | The table does not classify `info/refs?service=git-receive-pack`, so push discovery is refused. For bodies over `http.postBuffer` git first sends a flush-only probe POST to `git-receive-pack` (verified in `remote-curl.c`, `probe_rpc`); it has no commands, so it is refused and large pushes fail | Classify receive-pack discovery; answer the probe without spending the permit; add both to T8 |
| FB4-13 | Minor | Routing isolation | "Routing never crosses databases"; the only exception is the erasure coordinator (data-platform §4.5 l.495; P2) | Intake for agent B reads agent A's `results` to resolve an `attested_result` (trust §4.3; orchestration §6.1). That is a second cross-database path outside L1–L3 and the tests | List it as a coordinator path with its own guard, or take FB4-S03 |
| FB4-14 | Minor | Restore / contract | "A different `result_id` for a known correlation ID is a bug: alert, do not process" (orchestration §4.3 l.527) | A Result delivered in the lost window is gone after the restore; the item is released and finishes with a new `result_id`. A compliant receiver refuses the only valid Result | Carry the generation in the Result; allow replacement when it is newer |
| FB4-15 | Minor | M0.5 exit | Criteria 1 and 8 (roadmap l.23, l.30) | Criterion 1's grep fails on live text: area state `quarantined` (execution l.291, l.709) and "ingress gateway" in six current documents. Criterion 8 requires Standard Webhooks verification "in n8n and Kestra", but orchestration §7.1 says Kestra cannot and C21 is n8n-only at M2 | Reword 1 as "no live use"; drop Kestra from 8 |
| FB4-16 | Minor | Operator identity | "No API edits a principal's roles, so a stolen token cannot grant itself rights" (orchestration §8.1 l.827) | Operations §3.6a and §8.1 define `ao operator add`, `disable` and `grant` (l.487, l.941). Token lifetime is 15 min or 8 h there, against 90 days in orchestration §8.1 | One owner; delete the imperative commands or the claim |
| FB4-17 | Minor | Testing | An in-memory fake of the storage client that passes the contract tests (TD-21 l.95; architecture Testing) | Round 1 (FB-17) conceded dropping this fake. For M1 scenarios 7 and 9 it must re-implement guards, epochs and reservations: the "two implementations" the requirements doc rejects for SQLite | Recorded HTTP fixtures verified against the real service, or FB4-S08 |

## 3. Simplifications

| ID | Rating | Remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB4-S01 | High | Subject-index and scan erasure of area files, the `workspace_sweep` kind (the only maintenance job that holds a slot), per-slot operator review. Replace with: erasure resets every area copy and deletes all retained scratch | R29, and more strongly: also closes FB4-08. Areas are "a convenience, never state" (execution §2.1) | A re-clone per slot after each erasure, which is a rare admin act | Low |
| FB4-S02 | High (visible) | The Relay in v1: the `relay` credential kind, identity mapping, evidence modes, relay clauses in `may_approve`, relay rate limits, C17. Approvals go through `ao approve`; the orchestrator gets the `human_request.opened` event and posts a notice | Individual principals approve; service credentials never do. Resolves FB4-05 | Approvers need CLI or VPN access; slower answers, longer parks. Reverses round-2 decision 7 | Medium; `via: relay` is additive |
| FB4-S03 | Medium (visible) | `attested_result` parts, `accept_results_from`, `declassify`, Result `upstream`; fix the `service` ceiling at `external` | R9 holds trivially. Every factory Run is `external` from bind (trust §1.4 "allowed to saturate") and a plain part is already the documented laundering residual | No `user`-ceiling orchestrator flows | Medium; additive part type |
| FB4-S04 | Medium | The pre-call reservation round trip in M1 (operations §1.5). Charge at settle with the Session entry; stop when spent ≥ cap; charge an interrupted call at worst case on recovery | "Reaching a Budget stops the Run". With no daily scope a Run's calls are serial | Overshoot of at most one call, about $0.23 by §1.12's own numbers | Medium; needed when a daily cap lands |
| FB4-S05 | Medium | Processing acknowledgement: `POST …/ack`, `require_ack`, the redelivery schedule and two delivery states (orchestration §4.5) | At-least-once delivery plus lookup. O5 already requires an inbox and cursor reconcile | A router crash after `2xx` is found at its next reconcile instead of by redelivery | Low |
| FB4-S06 | Medium (visible) | Hash chains on `audit_events`, `auth_events`, `operator_events`, `egress_log` and `memory_decisions`; keep the ledger's chain | Tamper evidence where it defends anything: the in-database chains guard against A5, which the threat model excludes. Removes FB4-09 | Weaker claim in requirements item 4, which must be amended | Low |
| FB4-S07 | Medium | Area trust labels: `label`, `label_trust`, `area_writes.writer_trust`, `ao area relabel`. Areas are always `external` | Exposure no longer decides asks; a checkout makes the area external anyway | An operator cannot mark an area trusted | Low |
| FB4-S08 | Medium | The in-memory storage fake | FB-17 as conceded; M1 scenario 10 via recorded fixtures | Fixture upkeep | Low |
| FB4-S09 | Medium (visible) | Memory Stages C and D out of M6 into Later | Stages are already gated and "not delivered" on failure; M6 keeps B | Reverses the four-channel product decision | Medium; schema seams remain |
| FB4-S10 | Low | The broker `derive` call. Derivation is pure templating over the stored arguments and the declaration, so put it in the shared contracts module beside `sink_policy`; the broker still recomputes at send | CX3-01 binding unchanged; removes FB4-11 | Two call sites of one module must stay in step (golden tests) | Low |
| FB4-S11 | Low | Virtual-clock fair sharing, the wait-bound formula and its M3 simulation (execution §4.3). Use priority plus FIFO with per-source caps. This was FB3-S18; it is neither applied nor recorded in the ledger | Bounded queue, no starvation of other sources via the per-source cap | A weaker stated bound | Low |
| FB4-S12 | Low | "Consumed approvals" as ledger S-records. Invalidate every open or answered approval at restore instead | No approval is usable twice after a restore; items are `blocked(restore_review)` anyway | Operators re-approve after a restore | Low |
| FB4-S13 | Low | The broker's effect-receipts file (trust §5.7); fold it into the ledger or drop it | The recovery report still lists blocked items | Effects made after the restore point by Runs that already finished are not listed | Low |
| FB4-S14 | Low | Kestra in C24 and in M0.5 criterion 8 | The contract is plain HTTP; one orchestrator proves it | Kestra is documented, not tested | Low |

## 4. Detail: Major findings and Simplify-High items

### FB4-01. Work in a private area does not survive a park

By default every credentialed effect asks, so the first `git_push` of the flagship flow parks. Three statements combine badly:

- The park stashes scratch only and frees the slot (execution §6.8).
- Resume takes any free slot, and areas are per-slot copies that other Runs mutate in the meantime (§2.4, §1.5).
- Trust §3.5 exempts git commits from snapshotting because the id is immutable. Immutable is not the same as present.

After resume the commit object is absent or the working tree has been reset. The journal `start` has already consumed the approval, and the tool then fails locally. The model must rebuild the commit, which gives a new SHA, a new digest and a new approval. This repeats until an admin chooses "always allow"; other gated calls and `ask_user` parks mid-work hit it too.

"The marker says so" tells the model about the loss; it does not prevent it. The fix is small: bundle the named commit at park, bounded like `max_stash_bytes`, and restore it at resume.

### FB4-02. The git canonical operation is underivable from its stated inputs

The CX3-01 fix rests on derivation from stored arguments alone. For git, the destination `acme-repos` matches `/acme/` (all repos), while the declaration carries no repository and pushes to `origin`, which is runner state the model controls. The approval view in orchestration §9.2 shows a repository and a `new_id` that its own `arguments` do not contain. The broker can read the repository from the request path at send time, but at approval time it has nothing to compare against.

There are two ways out, and both contradict the current text:

- Bind the repository from Harness-reported state, which contradicts "nothing … comes from the Harness".
- Leave it unbound, which allows cross-repository retargeting of an approved push.

Explicit `repository` and `commit` arguments close it.

### FB4-03. Timeline is the wrong generation and the wrong restore detector

Four cases, each with its verification status:

- **Per-agent import.** Routes A and B of data-platform §5.7 rewind one agent's `result_seq` inside a running cluster. The timeline does not move, so a cursor `(g, 950)` stays valid while the agent is back at 900. The client skips the new Results 901–950, which is exactly the CX3-13 scenario. This follows from the design text.
- **Major upgrade.** `pg_upgrade` resets the new cluster to timeline 1; its source says "use timeline 1 to match controldata and no WAL history file" (verified). After an upgrade the stored timeline differs, so every agent enters Recovery mode, every unfinished item is blocked and every area is wiped. Clients holding a higher generation are not covered by the "older gets 409" rule. The next restore then re-issues generation 2 for a different history. Operations §2.9 hands the upgrade procedure to data-platform.md, which has none.
- **Triggered promotion.** After `pg_promote` or `pg_ctl promote`, Postgres writes only an end-of-recovery record and checkpoints later, while already accepting queries (verified in `xlog.c`). `pg_control_checkpoint()` can still report the old timeline, and detection runs only "at every start", so it would be missed [INFERENCE on which control-file field the function reads]. Plain `recovery_target_action=promote` takes the waiting checkpoint and is safe.
- **CloudNativePG (Later).** CNPG requires a unique `serverName` for a recovered cluster's archive (verified). A second restore from the original archive then cannot see the first restore's history file, so "higher than any in the WAL archive" does not hold there [INFERENCE on the consequence].

A further gap: "compares … then records" in §5.6 is not stated as one transaction with setting `agents.state`, so a crash between the two loses detection.

### FB4-04. M1 is not buildable or testable as written

- **Scenario 3 (ceilings).** Ceilings are scheduled for M3 (roadmap l.11, l.64; orchestration §0.6 l.89; trust §9.2 l.993). Orchestration §14 nevertheless puts C14, the whole trust table including relay and referenced-Result rows, in M1 (l.1395).
- **Scenario 5 (`ao run`).** It needs the operator listener, a principal, a token and the `admin` check; C33's role matrix is marked M1. Roadmap M4 introduces "individual operator principals with the roles".
- **Journal.** Execution §0 says the journal exists "from M1" (l.31); the roadmap puts "the side-effect journal" in M2. M1's `write` and `bash` are workspace-class and I3 requires a committed journal `start`.
- **Harness restart.** With "a single incarnation, epoch 1" and recovery in M2, a crash leaves the item `running` and its correlation ID bound; n8n polls `202` forever. No scenario or rule covers it.
- **Hidden scope.** Operations §8.3 (l.973) adds `attempt_payloads` manifests, scrubbing P1–P3 and price-table loading. Orchestration marks C15 (signed artefact links) and C5 (a delivery test) as M1. Data-platform §1.7 (l.203) lists three listeners, but the broker's authorise calls need the internal one. `ao deploy` registers schedules that cannot fire until M3.
- **Stub upstreams.** Trust §5.2 and §5.10 say the broker always uses verified TLS upstream. Scenario 1 against a local git stub then needs either a test CA in the broker or the `http` exception that only orchestration §4.9 and V3 mention.

### FB4-05. The Relay is a dangling dependency of the adapter and gateway removal

Round 3 removed built-in adapters, connectors and the ingress gateway and made Slack "the orchestrator's business". The Relay was kept, and it needs all of these at once:

- **Operator API access.** The `…/decision` route is on the operator listener (orchestration §12), which is bound to loopback or VPN (data-platform §1.3 l.143).
- **Intake access**, for chat Triggers.
- **A path to and from Slack.** Interactivity needs public HTTPS or Socket Mode, and invariant 5 says only the broker has internet.

TD-1's image list and the topology tables do not include it. Orchestration §1.2 expects "the same n8n instance" may relay, but invariant 3 (l.149) and T12 say the operator listener is not routable from the orchestrator network. C24, M4's exit slice, cannot be staged without resolving this.

### FB4-S01. Erase areas by reset

Areas are disposable by definition and are wiped wholesale after every restore. Using the same reset for erasure removes a maintenance kind, the slot-holding maintenance path, the unowned file scan and the per-slot review. It also makes the guarantee true for compressed content.

### FB4-S02. Defer the Relay

The steady-state target is under five approvals per agent per day. `ao approve` plus a notification event covers that without a new credential kind that reaches the operator API. The Relay's own residual, that it "can never approve `destructive`" because it may not display the view faithfully, shows it is the weakest approval path.

Decision for the maintainer: this trades approver convenience for removing an unspecified component from M4. If the Relay stays, FB4-05 must be designed out instead.

## 5. Internal contradictions

- **Glossary term.** Execution §0 says the glossary carries **Workspace area** (l.33, l.45); the glossary defines **Private area** and lists "Workspace area" under Avoid.
- **Journal modes.** Journal `idempotency` is `none|key|reconcile` (execution l.376) and §5.3 has no row for `natural`, which `git_push` declares (trust l.483, §5.8).
- **Per-agent workspace default.** 120 GiB (execution §2.1, §7) against 80 GiB (requirements item 8 l.122; architecture example). The architecture example itself totals 140 GiB at S = 4: 4 × 25 GiB of areas plus 20 GiB of scratch plus 20 GiB of retention.
- **Shedding.** Architecture "Intake" says the queue "sheds low-priority items", roadmap M3 lists "shedding" and operations has `ao_intake_total{result="shed"}`. Execution §4.4 says nothing is accepted and then dropped.
- **Maintenance leases.** Memory MEM-11.1 says in-flight jobs "expire at the lease" (l.853); execution §4.7 gives maintenance jobs incarnation ownership with no wall-clock lease.
- **Artefact-link key.** The delivery module signs links (operations §3.7 l.505), against "held by the data service" (orchestration §5) and "the claim response is the final request to send" (data-platform §3.5).
- **Orchestrator credentials.** "Separate credentials for intake and for result retrieval" (operations §3.6a item 7 l.493), against the `grants.yaml` example where `n8n-coder` holds both.
- **Erasure in Recovery mode.** Such agents "run these jobs first" (data-platform §6.2 step 2; execution §4.7) but are "cannot be reached … `pending`" in step 5 (l.660).
- **Dangling references.**
  - Trust §5.2 cites "acceptance test S18 of execution.md" (l.666); execution has S1–S15.
  - Trust §5.2 sizes networks for "(S + B)" (l.664); B was removed with borrowed slots.
  - Data-platform §6.1 cites "execution §11.3" (l.650); the inventory is §10.3.
- **Ledger omission.** FB3-S18 appears in neither the "accepted" nor the "technical resolutions" list, although the ledger says no finding was rebutted (see FB4-S11).

## 6. What could not be verified

- **GitHub receive-pack discovery.** Whether `info/refs?service=git-receive-pack` needs a write-scoped token (FB4-12) is from general knowledge; the git large-push probe was checked in source.
- **`pg_control_checkpoint()` field.** That its `timeline_id` is the last checkpoint's copy rather than the current insert timeline is inferred from the function's description. The fast-promotion ordering was verified.
- **CNPG consequence.** The timeline-monotonicity failure follows from the verified `serverName` rule, but was not tested.
- **Lock order.** The deadlock in FB4-10 depends on statement order the specs do not fix.
- **Not re-checked this round.** n8n, Kestra and Slack documentation claims; Anthropic and OpenAI pricing and SDK claims; the Idempotency-Key draft dates; Docker Desktop behaviour for `isolated` mode; whether `docker network connect` attachments survive restarts; `pg_textsearch` term removal after delete. The specs already tag most of these as spike items.