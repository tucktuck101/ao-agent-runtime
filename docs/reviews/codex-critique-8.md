## 1. Verdict

**Not ready to close: 0 Critical, 3 Major, 4 Minor. No Simplify-High items.**

The remaining Majors concern erasure replay, workspace refilling during erasure, and restoration of withdrawn egress authority.

**Correct as written:**

- Required correlation IDs coherently replace uncorrelated Trigger deduplication and coalescing.
- Staged reads now participate immediately in erasure fencing.
- Recovery-marker deferral preserves pending approved calls and provider ordering.
- Agent-local `slot_tasks` and egress versions remove the previously identified cross-database atomicity requirements.
- `agent_state.mode` is consistently the recovery authority.
- Key-pair enrollment, challenge authentication, revocation and bootstrap recovery provide an implementable operator lifecycle.
- `effect_unshaped` correctly separates mandatory asks from avoidable approvals.

**Evidence convention:** document contracts were verified in the repository. Every failure scenario below is **[INFERENCE]** from those contracts, not an observed implementation failure.

Abbreviations: **P** data-platform.md; **E** execution.md; **M** memory.md; **T** trust-and-egress.md; **R** orchestration-and-operators.md—all under `docs/design/`.

## 2. Findings

| ID | Severity | Area | Claim attacked / location | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX8-01** | **Major** | Erasure replay | P **§5.4 E-record lifecycle**, **§6.2 steps 6–7**; M **MEM-9.7 cancellation** | Pass 1 purges confirmed content. During the next review, an admin cancels the remaining erasure. The finalisation records no content keys and replay skips it. Importing an earlier bundle resurrects the already-purged content. | Preserve and replay confirmed deletions even when the overall operation is cancelled. Cancellation should stop further passes, not discard the replay record of completed purges. |
| **CX8-02** | **Major** | Workspace erasure | E **§2.8 When**; M **MEM-9.7 End condition**; P **§6.2 step 6**, **P15** | An area reset is acknowledged, immediately scheduling population. Population re-clones the unchanged upstream containing the subject. A subsequent empty database scan satisfies every stated end condition while the unscanned area again contains the subject. | Serialize final workspace cleanup and finalisation against refilling and new area bindings. Defer repopulation until completion, or establish that its upstream is clean. Define subsequent ingestion explicitly as new content. |
| **CX8-03** | **Major** | Restored security policy | T **§3.9 Where it lives / Scope of effect**; P **§5.4 Classes**, **§5.7 Import**, **§5.9** | An operator removes an `auto_effects` permission. Importing an older bundle restores the permission from `egress_config_versions`. Ledger replay covers credentials and erasures, not restrictive egress-policy changes. After recovery opens, queued work performs the withdrawn effect without approval. | Restore current operator policy before opening, or ledger restrictive policy changes. Recovery must expose and require explicit acceptance of any reinstated authority. |
| **CX8-04** | Minor | Population admission | E **§2.8 It binds the slot / When**, **§4.1 claim transaction** | The first population job is open for its target slot, but claim selection excludes slots with an open population job. The population job consequently excludes its own idle target. The failure-backoff text also says the slot remains selectable, contradicting that exclusion. | Exempt the claiming population job itself; distinguish ordinary-Run admission from population admission and define backoff eligibility consistently. |
| **CX8-05** | Minor | Removed briefing limit | T **§7.2**, **§9.3 `external_item_chars`** versus M **MEM-4.7** | An implementation following T truncates learned Facts at 400 characters, although M explicitly removes any external-specific length cap. Material near the end of an otherwise fitting Fact disappears solely because its writer was a Run. | Remove `external_item_chars` and its truncation rule; use the shared retrieval budget. |
| **CX8-06** | Minor | Erasure schema | M **MEM-3 `facts.edited_from` and `superseded_by`**, **MEM-9.6 rule 1** | An operator creates self-contained Fact B from A. Redacting A’s evidence deletes A, but B’s `edited_from REFERENCES facts` prevents that deletion. Cascading deletion instead would violate B’s stated independence. | Give informational references explicit deletion semantics, such as `ON DELETE SET NULL`, and permit that bookkeeping update. Address `superseded_by` references similarly. |
| **CX8-07** | Minor | Steering residue | `docs/architecture.md` **Decisions → Intake** versus `docs/roadmap.md` **M8 / Later** | Architecture calls steering “Later (M8)”, while the roadmap expressly excludes steering from M8. An implementer receives conflicting milestone scope for a removed mechanism. | Remove “(M8)” from the architecture entry. Keyed threads land in M8; steering remains Later. |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX8-S1** | **Simplify-Medium** | Remove the broker’s read-decision cache and its separate cached authorization path. **Location:** T **§5.6**, **§5.10**, **§9.3**. Retain batched read logging. | Allowlisted reads, current-policy enforcement, ownership fencing and broker-only egress remain. Effects already use per-request authorization. | Additional short transactions; reads fail immediately rather than after cache expiry during a data-service outage. Measure the overhead at the stated request limits. | Low: introduce a correctly scoped, policy-versioned cache if profiling warrants it. |
| **CX8-S2** | **Simplify-Low** | Exclude Trigger submission from the generic 24-hour `Idempotency-Key` response-store mechanism. Use its permanent correlation binding alone. **Location:** technical-decisions **TD-6**; R **§2.5**, **§12**. | Idempotent intake, fingerprint conflicts, permanent identity retirement and exactly one Work item remain. Correlation handling already supplies the stronger contract. | Trigger submission becomes an explicit exception to the generic write convention. | Low: restore generic response caching if an actual additional operation requires it. |

## 4. Detailed Major findings

### CX8-01 — Cancellation forgets deletions already performed

The round-7 cancellation finalisation fixes unwanted reopening of cancelled requests, but creates a different replay failure.

The contracts explicitly allow:

1. A reviewed pass to purge confirmed hits.
2. Release of its holds.
3. Cancellation during a later scan or review.
4. A cancelled finalisation containing **no content keys**, which replay **skips**.

P §6.2 nevertheless states that “hits already purged stay purged.” That is false across the supported import path:

- Export agent A before erasure.
- Purge a confirmed Session entry during pass 1.
- Cancel before completing the next pass.
- Import the older bundle.
- Replay skips the cancelled erasure.

The import restriction does not prevent this: cancellation has finalised the erasure, so import is permitted.

**Recommended repair:** finalise cancellation with the accumulated confirmed keys and replay those keys. Skip only work that was never confirmed. A cancellation before any purge can legitimately contain an empty set.

This is distinct from FB7-07: the cancellation record now exists, but its contents lose necessary security history.

### CX8-02 — “Was reset” does not establish absence at completion

E §2.8 requires a population job whenever an `area.reset` is acknowledged. The erasure end condition requires only that those acknowledgements occurred—not that the areas remain empty or clean.

A concrete trace needs neither a malicious Harness nor fresh operator input:

1. Agent C has a populated repository containing the subject, but no database hit.
2. Erasure resets C’s area and receives its acknowledgement.
3. The ordinary population mechanism clones the same repository again.
4. Population finishes before the next cutoff.
5. All Runs from the preceding cutoff have ended.
6. The scan finds nothing because area files are expressly unscanned.
7. Erasure reports completion with the subject inside C’s area.

[Git’s primary documentation](https://git-scm.com/docs/git-clone) confirms that cloning fetches repository history and normally checks out an initial branch. Resetting the local copy changes neither that history nor the upstream.

The stated exclusion for dishonest Harness acknowledgements does not cover this case: every component follows the design correctly.

**Recommended repair:** establish a final mechanical boundary preventing area repopulation and new bindings until cleanup and finalisation have completed. Merely waiting for population jobs would not help: their successful output is precisely the surviving copy.

### CX8-03 — Policy rollback can restore automatic authority

Moving egress versions into the agent database correctly makes `always_allow` atomic with its answer. It also means logical import rewinds those versions while the surrounding control plane remains current.

T §3.9 discusses only the safe case: a restore loses a later addition, causing another approval. The reverse direction is missing:

1. Export with automatic push permission enabled.
2. Remove that permission through an operator deployment.
3. Import the earlier bundle.
4. Replay the specified security records.
5. Open recovery after reviewing blocked items.
6. A queued item pushes without asking.

Neither the recovery report nor recovery-open prerequisites require review of reinstated egress authority. Invalidating approvals does not protect an effect that the restored `auto_effects` now permits without approval.

**Recommended repair:** retain current operator policy independently of rewound content, reapply it before opening, or replay restrictive changes. If policy rollback is intentional, show the authority expansion and require its explicit acceptance—not merely the generic recovery-open action.

## 5. Internal contradictions

These are counted above rather than duplicated:

| Locations | Contradiction |
|---|---|
| P **§6.2 step 6** versus **§5.4 / step 7** | Already-purged hits stay purged, but cancellation discards their replay keys—CX8-01. |
| E **§2.8** versus M **MEM-9.7 End condition** | Reset acknowledgement immediately enables refilling, while historical acknowledgement is treated as sufficient workspace cleanup—CX8-02. |
| E **§2.8** versus **§4.1** | Population must claim its target, but an open population job excludes that target—CX8-04. |
| T **§7.2 / §9.3** versus M **MEM-4.7** | External-only 400-character truncation both exists and is expressly absent—CX8-05. |
| M **MEM-3** versus **MEM-9.6** | Self-contained operator edits survive source deletion, but their foreign key prevents it—CX8-06. |
| Architecture **Intake** versus roadmap **M8** | Steering is both assigned to M8 and excluded from it—CX8-07. |

The searches found no other live dependency requiring restoration of uncorrelated Triggers, coalescing, a `trust_ceiling` column, the run directory, or the retired no-effect settings.

## 6. What could not be verified

- **No implementation was exercised.** The repository contains design documents and package scaffolding. No files were modified; no tests, builds, linters or benchmarks were run.
- Capacity, scan/REINDEX duration, population bandwidth, retrieval quality and recovery-time targets still need their specified measurements.
- Docker Desktop isolation, PID-exhaustion cleanup, network reattachment and secret-directory rescanning still require the named spikes.
- Provider pricing/tokenizer details, extension packaging/version claims, and n8n/Kestra execution behavior were not independently revalidated in this review.

Primary-source checks confirmed the relevant [PostgreSQL lock conflicts](https://www.postgresql.org/docs/18/explicit-locking.html), [transaction timeout](https://www.postgresql.org/docs/18/runtime-config-client.html#GUC-TRANSACTION-TIMEOUT), [PITR behavior](https://www.postgresql.org/docs/18/continuous-archiving.html), [foreign-key deletion defaults](https://www.postgresql.org/docs/18/ddl-constraints.html#DDL-CONSTRAINTS-FK), [Docker isolated gateway semantics](https://docs.docker.com/engine/network/port-publishing/#gateway-modes), [Standard Webhooks signing](https://raw.githubusercontent.com/standard-webhooks/standard-webhooks/main/spec/standard-webhooks.md), and [Anthropic tool-result ordering](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls). These primitives support the corrected mechanisms but do not establish the unimplemented end-to-end guarantees.