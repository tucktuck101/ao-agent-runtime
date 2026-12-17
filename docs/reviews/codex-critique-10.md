## 1. Verdict

**Not ready to close: 0 Critical, 4 Major, 2 Minor. No Simplify-High items.**

The remaining Majors concern incomplete import cleanup, the git approval boundary, post-forward overload handling, and the new transaction-derived erasure cutoff.

**Correct as written:**

- Restoring deploy-loaded rows as history preserves references without reactivating old policy. The `deploy_current` cutover addresses CX9-01 correctly.
- Correlation ownership now survives service-credential rotation. One stale Memory definition remains below.
- Platform-ID pinning and per-request `kid` checks close the previously identified authentication gaps.
- Resetting held agents’ areas again, and resetting slots left by wait-set Runs, closes FB9-01.
- Every agent is now scanned each pass, including held agents.
- Restore progress gates recovery opening; removing `erasure_fenced` does not weaken fencing when cancellation is atomic.
- Searches found no live dependency on erasure callbacks, telemetry-profile selection, the approval storm breaker, forced checkpoints, or cutoff-margin settings.

**Evidence:** repository contracts and the primary sources cited below. All failure traces are **[INFERENCE]**, not observed implementation failures. No files were modified; no tests, builds or benchmarks were run.

Abbreviations: **P** = `docs/design/data-platform.md`; **T** = `docs/design/trust-and-egress.md`; **M** = `docs/design/memory.md`; **R** = `docs/design/orchestration-and-operators.md`; **E** = `docs/design/execution.md`.

## 2. Findings table

| ID | Severity | Area | Claim attacked / location | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX10-01** | **Major** | Import abort / erasure | P **§5.7 Import, steps 1–2**, especially line **668**; **§6.1 inventory** | Import loads Session data, then fails during post-data or migration. `--abort` changes the state to `needs_import`, whose erasure job has “nothing to scan,” but no step drops the partially restored database or removes copied live blobs. A subsequent erasure can report complete while those bytes remain inside the platform. | Make abort perform durable, resumable cleanup of the partial database and imported live objects before treating the agent as having nothing to scan. Failed cleanup must remain inventoried and block completion or receive an explicit disposition. |
| **CX10-02** | **Major** | Git approval boundary | T **§3.5**, line **445**; **§3.6**, line **461**; **§3.10 step 4**, line **553**; **§5.4 git adapter**, line **681** | An operator approves benign commit C to ref R. A compromised runner sends that exact command list but a valid pack containing C’s required objects **and an unrelated sensitive blob B**. The digest matches because it covers repository/ref/new-id only; the broker streams B upstream under the approval. Standard Git can retain the additional object. | Do not treat command-list equality as approval of the entire upload. Have a trusted path construct the transferred object set from the approved commit closure, or validate and bind the complete immutable upload before forwarding it. |
| **CX10-03** | **Major** | Broker completion / overload | T **§5.6 “Data service busy”**, line **727**; **§5.10**, line **799** | Authorization succeeds, the permit is spent, and a non-idempotent upstream effect succeeds. The subsequent completion call receives `429`. The specified response is nevertheless `503 retry_later`, “nothing forwarded and no permit used.” That presents an already-executed operation as safely retryable rather than completed or unknown. A replacement call can duplicate the effect. | Distinguish pre-forward authorization refusal from post-forward completion failure. Retry completion independently; preserve the upstream outcome. If it cannot be established durably, return `effect_unknown` and retain unknown-effect handling—not the pre-send retry response. |
| **CX10-04** | **Major** | Erasure cutoff completeness | P **§6.2 step 2**, line **750**; M **MEM-9.4 “Content since the previous cutoff”**, line **699** | A backend receives its first command, is descheduled before publishing `xact_start`, and is absent from the coordinator’s active-transaction minimum. It later inserts content using `now()`, whose value is the earlier first-command timestamp. The insert commits after that pass’s snapshot, but its timestamp precedes the cutoff, so subsequent delta passes omit it permanently. | Do not derive completeness from transaction-start timestamps plus `pg_stat_activity` alone. Use server-controlled write-time stamps with the required visibility protocol, a suitable MVCC-based boundary, or complete rescans. Specify this startup/publication race explicitly. |
| **CX10-05** | Minor | Stable principal cutover | M **MEM-7.1**, line **516**, versus R **§2.3**, line **196**; P **§4.8**, line **548** | Memory still defines a non-person `actor_id` as the credential ID. Separately, credential-only ingress-scope mappings remain keyed to replaceable credential rows. Rotating A to B can therefore preserve correlation ownership while losing a subject-scope mapping or recording two different actor identities. | Define service `actor_id` consistently as the service principal. Bind integration scope mappings to that principal, or explicitly migrate credential-specific mappings during rotation. |
| **CX10-06** | Minor | Milestone dependencies | M **MEM-1.2 safety S6/S7**, lines **105–106**, and **MEM-1.4**; `docs/roadmap.md` **M5 and M7** | Stage A’s M5 delivery gate requires the integrated platform erasure loop, holds and workspace-reset behavior. Those mechanisms are scheduled for M7. An implementation following the roadmap cannot substantiate the complete Stage A delivery gate at M5. | Schedule the safety-critical erasure foundation before the Stage A delivery gate, leaving operational hardening in M7, or explicitly move the delivery decision. Do not waive the safety rows. |

## 3. Simplifications table

| ID | Rating | What to remove or merge — location | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX10-S1** | **Simplify-Medium** | Remove delta-pass timestamp selection and the live-transaction cutoff machinery; scan retained content completely on every reviewed pass. **P §6.2 step 2; M MEM-9.4.** | R29’s reviewed erasure loop, operator confirmation, holds, cascades and workspace end conditions remain. It removes the permanent-skip failure in CX10-04. | More scan I/O and longer passes at large retained volumes. The existing scan slots still bound concurrency; measure this cost before choosing the optimization. | Medium: introduce an incremental scan protocol later, with an independently specified visibility proof and conformance cases. |
| **CX10-S2** | **Simplify-Low** | Remove timed retransmission of `human_request.opened` reminders at 50%/90%. **R §9.6; §13 `approvals.reminders`.** | Durable initial notification, expiry, `ao inbox`, and the primary operator alert path remain. No stated response-time guarantee depends on reminders. | Operators receive fewer prompts before expiry. | Low: add a reminder job and notification identity rules when pilot evidence shows missed requests. |

## 4. Detailed Critical and Major findings

### CX10-01 — `needs_import` does not mean that no content exists

**Verified contracts:**

1. P §5.7 restores pre-data, data and post-data in separate passes.
2. `--exit-on-error` stops restoration; it does not roll back earlier successful commands.
3. The new abort path changes the registry state to `needs_import` and declares that its erasure job has nothing to scan.
4. No abort cleanup of the partial database or copied live blobs is specified.

PostgreSQL distinguishes [`--exit-on-error` from `--single-transaction`](https://www.postgresql.org/docs/18/app-pgrestore.html): the latter provides all-or-nothing application; the former does not. Even a single transaction for one pass would not undo a previously completed data pass.

**Concrete trace:**

- An older bundle contains subject S in `session_entries`.
- Its data pass succeeds.
- The post-data index build fails.
- The operator uses `ao import --abort` so platform-wide erasures are no longer blocked.
- An erasure of S skips this agent as having nothing to scan.
- S remains in the partially restored live database.

This is not the documented backup exclusion: these are restored live-store bytes, not the retained export bundle.

**Repair:** abort must establish the claimed empty state, not merely name it. Cleanup should be resumable and inventoried. A later import must also retain the erasure-replay obligations; absence during an erasure must not silently count as successful coverage.

### CX10-02 — An approved ref update does not constrain every object uploaded

**Verified contracts:**

- The canonical git operation contains destination, repository, verb and `{ref,new_id}` updates.
- The broker parses that command list, checks its digest, then streams the pack without inspecting or reconstructing it.
- The threat model explicitly includes arbitrary runner code.
- §3.5 claims that git’s object identity makes the approved bytes safe.

A commit hash binds the commit’s reachable content. It does **not** establish that an attacker-supplied pack contains only that content.

Git’s primary sources describe separate command-list and pack transfers:

- [Pack protocol — reference update request and packfile transfer](https://git-scm.com/docs/gitprotocol-pack)
- [receive-pack quarantine and migration](https://git-scm.com/docs/git-receive-pack#_quarantine_environment)
- [Receive-pack implementation](https://github.com/git/git/blob/master/builtin/receive-pack.c)
- [Temporary object-directory migration](https://github.com/git/git/blob/master/tmp-objdir.c)

The receive path checks connectivity for the requested updates and migrates received objects; it does not turn command-list equality into a prohibition on additional valid objects.

**Concrete trace:** with `auto_effects: []`, approve C→R. The hostile slot supplies a valid pack containing the necessary closure plus blob B, while leaving C and R unchanged. B crosses the credentialed sink without appearing in the approved operation.

Repository branch protections do not address this: the approved ref update can be entirely valid.

**Repair:** give git the same substantive property as the broker-built HTTP path: the trusted sender determines the upload from approved immutable content. Merely hashing the command prefix is insufficient.

### CX10-03 — Completion overload cannot undo forwarding

The request lifecycle establishes this order:

1. Authorize and consume the permit.
2. Forward.
3. Receive the upstream response.
4. Report completion.

The new busy-handling paragraph applies the same “nothing forwarded” response to failure at steps 1 **and 4**. Those cases are fundamentally different.

**Concrete trace:** an automatically allowed `slack_post` succeeds upstream. Its completion report receives `429 agent_busy`. The tool receives the documented retryable `503`, without an unknown-effect result. A subsequent model call repeats the post under a new journal key; the earlier effect-key guard does not deduplicate a new logical call.

**Repair:** a post-forward completion failure must never enter the pre-forward refusal path. Preserve a known response while retrying bookkeeping, or expose an unknown outcome and preserve the journal’s reconciliation/blocking semantics.

The acceptance case should saturate the internal completion path **after** the stub upstream commits its effect.

### CX10-04 — Activity publication is not atomic with the timestamp used by `now()`

The round-9 change correctly handles a transaction that is **already published** in `pg_stat_activity` and stalls during commit. PostgreSQL clears the activity timestamp after the commit becomes visible. That part is sound.

The missing case is transaction startup:

- PostgreSQL’s `StartTransaction()` normally assigns `xactStartTimestamp` from the first command’s previously recorded `stmtStartTimestamp`.
- It then publishes that value with `pgstat_report_xact_timestamp()`.
- Another backend can inspect activity before that publication.

Primary sources:

- [`StartTransaction()` in PostgreSQL 18](https://github.com/postgres/postgres/blob/REL_18_STABLE/src/backend/access/transam/xact.c)
- [Backend activity publication and snapshot code](https://github.com/postgres/postgres/blob/REL_18_STABLE/src/backend/utils/activity/backend_status.c)
- [Monitoring-statistics visibility semantics](https://www.postgresql.org/docs/18/monitoring-stats.html)

**Counterexample [INFERENCE]:**

1. Writer W records first-command time `t0`, then is descheduled before publishing its transaction timestamp.
2. The coordinator records cutoff `t1 > t0`; W contributes no `xact_start`.
3. The scanner takes its snapshot.
4. W resumes, inserts the canary with `created_at = now() = t0`, and commits.
5. The current snapshot cannot see it; later delta passes reject it because `t0 < t1`.

No configured timeout or amount of commit slack is involved. This is a flaw in the new exact-boundary claim, not a request to restore the removed margin settings.

**Repair:** use a boundary protocol that covers unpublished startups. A dedicated server write-time field can avoid backdating a newly inserted row to command receipt, provided every scan-class write follows that rule. Complete rescans are the simpler alternative.

## 5. Internal contradictions

| Locations | Contradiction |
|---|---|
| P **§5.7 abort** versus **§6.1 erasure inventory** | An incomplete import is treated as containing nothing, although successful restore passes can already have committed inventoried content — **CX10-01**. |
| T **§3.5 approved bytes** versus **§3.6 / §5.4 streamed pack** | The git exception equates immutable commit identity with control of the whole attacker-built upload — **CX10-02**. |
| T **§5.6 lifecycle diagram** versus **“Data service busy” / §5.10** | Completion happens after forwarding, but its overload response asserts that forwarding did not happen — **CX10-03**. |
| M **MEM-7.1** versus R **§2.3** | A service actor is both the replaceable credential and the stable principal — **CX10-05**. |
| M **MEM-1.2 / MEM-1.4** versus roadmap **M5/M7** | The earlier delivery gate requires mechanisms scheduled for the later milestone — **CX10-06**. |

The cutoff defect is an invalid visibility proof rather than a direct textual contradiction.

## 6. What could not be verified

- **Runtime behavior:** the repository contains design documents and package scaffolding, not implementations of these protocols.
- **Measurements:** broker request counts, pool latency, erasure scan/reset duration, full-rescan cost, REINDEX time, restore times and memory-quality gates remain unmeasured.
- **Deployment behavior:** Docker Desktop isolation, runtime network reattachment, secret-directory rescanning and PID-exhaustion cleanup were not exercised.
- **Git hosting differences:** the pack finding is supported by standard Git behavior; GitHub-specific retention and retrieval of additional unreachable objects was not exercised.
- **Third-party breadth:** provider billing/pricing details, every extension-version claim, and n8n/npm/pip integration behavior were not independently revalidated.

Primary-source inspection **did** confirm Docker’s isolated-gateway semantics, Standard Webhooks’ signing form, PostgreSQL’s restore transaction options, and the checkpoint-free WAL-timeline lookup used by the revised restore detector.