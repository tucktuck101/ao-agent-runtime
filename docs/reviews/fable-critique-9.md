# Round 9 review (Fable): FB9

Abbreviations: P = data-platform.md, M = memory.md, E = execution.md, R = orchestration-and-operators.md, O = operations.md, T = trust-and-egress.md, G = GLOSSARY.md, RM = roadmap.md. Line numbers are from the current files.

## 1. Verdict

**No Critical faults. One Major fault (FB9-01). Thirteen Minor faults. No Simplify-High items; one Simplify-Medium and four Simplify-Low.**

The Major is in the erasure end condition again. Area copies are reset exactly once, at the close of the first review. A later hold, and any wait-set Run that unbinds and rebinds, can leave subject content in an already-reset area, and the erasure still reports `complete`. This is a flaw in the round-8 fix (FB8-S01), not a re-raise of FB8-01.

Round-8 mechanisms I checked and found sound as written:

- **Cancelled-erasure replay:** the `cancelled` finalisation record carries the purged content keys and replay applies them (P §5.4, §6.2 step 7, P15).
- **Deploy-loaded policy:** egress versions, tool declarations and prices are excluded from the bundle, `policy_applied_at` is cleared on restore, and `ao recovery open` is gated on it (P §1.4, §5.3, §5.6, §5.7; T §3.9; tests P10, P26, T22). Schedules are the exception (FB9-08).
- **Cutoff margin:** I read `xact.c` on `REL_17_STABLE`, `REL_18_STABLE` and `REL_19_STABLE`. In all three, `disable_timeout(TRANSACTION_TIMEOUT)` precedes `RecordTransactionCommit()` and deferred triggers run before the disable. The [INFERENCE] tag in P §2.5 and §9 can be dropped for 18 and 19.
- **Restore-detection ordering:** baseline recorded last; a crash repeats the loop (P §5.6, P14). This covers step 3 only (FB9-04).
- **S-records for key and role reductions**, the **`importing` exclusion in both directions**, the **population pool of one**, **hashed correlation IDs** in the erased Result and audit rows, and **per-request read authorisation with no cache** all hold, with the residue listed below.

Dangling dependencies from the round-8 removals:

| Removal | Residue found |
|---|---|
| Read-intersection fencing | `erasure_fenced` flag and its checks are now redundant (FB9-S01) |
| 8-hour operator token | No table or command left; `AO_TOKEN` override and a token-claims mismatch remain (FB9-13) |
| Runtime follow-ups and schedule tools | "Internal items" wording; "schedules only from `agent.yaml`" against M MEM-8.3; import does not re-register schedules (FB9-08, FB9-13) |
| Broker read cache | Capacity arithmetic not updated (FB9-11) |
| Extension-registered schedules | None found; glossary, `agent/README.md` and the `extensions` docstring agree |

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB9-01 | **Major** | Erasure end condition, areas | "A Run that starts later cannot copy pre-reset area content" (M MEM-9.7 l.759–767); "any other source it copies from is scanned or its agent is held" (E §3.4 l.510); gate S7 (M l.106); P §6.2 steps 3–6 | Pass 2 confirms a hit on agent C. C's Run had already applied the forwarded content inside its area clone, after C's one-time reset was acknowledged. The hold wipes scratch, not areas. The erasure completes with the subject in C's area. Detail in §4. | Every hold also creates `area.reset` for the held agent's slots. A slot a wait-set Run unbinds from or ends on is reset again. The end condition waits for those acknowledgements. |
| FB9-02 | Minor | Erasure scan coverage | "Scans every agent that has no hold" (M MEM-9.7 step 1 l.758; ADR-0011; RM M7) against "one child job per registered agent… in any agent state" (P §6.2 step 2 l.744) | A redaction or `--session` hold is on agent A when pass N's scan reaches it. A is skipped. Pass N+1 scans only rows stamped after cutoff N minus the margin. A's content from the window before cutoff N, including Triggers accepted during the hold, is never scanned. | Scan every registered agent in every pass (the scan is read-only), or keep the last scanned cutoff per agent. Align M, ADR-0011 and RM with P. |
| FB9-03 | Minor | O8 retry, loop termination | "May be retried at once… another `erased` Result to retry" (R §7.2 O8 l.664; R §3.6 l.442; E §3.4) | A non-terminal item's own Trigger input is the confirmed hit. Its Result is `failed/erased`, identical to a collateral cancel. An O8-conformant router resubmits the same input. Each pass finds it again, so no review closes clean; or the retry lands after the last cutoff and the subject is back after `complete`. | Set `input_erased: true` on the Result when the item's own payload was in the confirmed set. O8: retry only when it is absent. |
| FB9-04 | Minor | Fleet restore procedure | "No listener serves an agent until step 7 is done" (P §5.3 l.582–591); detection "so that a missed manual step cannot leave an agent open" (P §5.6 l.628); open gate (l.646) | `ao restore` dies after step 3 records the baseline, or the restore was done outside `ao restore`. The next start sees no timeline difference. Steps 4–7 never ran, yet the open gate's conditions are vacuously true: no tasks, no blocked items. Started items resume and answered approvals stay consumable. [INFERENCE: no marker is stated; P14 tests only the step-3 loop.] | Record per-agent restore progress keyed to the detected timeline. The data service runs steps 4–7 idempotently at start. `ao recovery open` requires the marker. |
| FB9-05 | Minor | Fleet restore ordering | Step 6 replays the ledger; migrations arrive only with `ao deploy` in step 9 (P §5.3). Import migrates first (P §5.7 step 5) | Restore to a point before an expand migration. The current binary replays erasures against a schema missing tables or columns its cascade handlers expect. The replay fails, or silently skips a store added since. [INFERENCE] | Run `ao-data migrate --all` after step 2 and before step 6, as import does. |
| FB9-06 | Minor | Operator sign-in | "A challenge relayed from another platform's listener does not verify" (R §8.1 l.770; P §4.2 l.467) | The platform ID comes from the challenge itself. Alice's key is on platforms P and Q. Q's listener fetches P's challenge and hands it to her CLI, which signs it. Q presents the signature to P and holds her token. Nothing requires the CLI to compare the ID with a pinned value. | `ao login --server` pins the platform ID. The CLI refuses a challenge naming another. Add the relay case to P16 and C35a. |
| FB9-07 | Minor | Key removal | "Tokens already issued expire within 15 minutes"; lost-key recovery is "register a new key and remove the lost one" (R §8.1 l.772–773) | A stolen admin key mints a token just before removal. For 15 minutes it can run `ao operator key add` or `ao operator add` and keep access. FB8-S04 recorded "key removal revokes at once" as the requirement kept. | Check on each request that the token's key ID is still registered; the token already names it (R §8.1). Or make the stolen-key procedure "disable, then re-key". |
| FB9-08 | Minor | Import, deploy-loaded state | The deploy-loaded list omits schedules and Objectives (P §1.4 l.172). Import step 9 re-runs "step 8… the price load" only (P l.670) | An operator removes a schedule from `agent.yaml`, then imports an older bundle. The bundle's schedule row is current again and fires after `ao recovery open`. | Import step 9 also re-runs §1.4 step 9. List schedules and `agent.yaml` Objectives as deploy-loaded. |
| FB9-09 | Minor | Import and erasure exclusion | "Every erasure is finalised, since an import is refused otherwise" (P §5.7 step 8 l.669); "a failed import leaves the state until it is repeated" (l.662) | (a) An erasure requested during an import writes its request E-record and queues. Step 8's replay meets an unfinalised request and "reopens" it beside the queued job. (b) An import that cannot succeed leaves the agent `importing` for good; no erasure can start anywhere on the platform. (c) The operator must drop the database before `ao import` marks `importing`, so the agent is `active` with no database in between. | (a) Replay skips requests that have a live `erasure_jobs` row. (b) Add `ao import --abort`. (c) `ao import` marks `importing` first, then drops. |
| FB9-10 | Minor | Later-pass scan, inventory | Only `human_requests` and Objective checklists are "rescanned whole" (M MEM-9.4 l.699; P §6.2 step 2) | `memory_scopes` (M l.241) and `entity_aliases` (M l.310) have no time column. A thread scope keyed by the subject's email, created after pass 1, is in no later pass. Separately, the plain correlation ID stays in the `work_items` envelope and in `human_requests.view` (R l.932); the `work_items` handler (P l.719) does not name it. | Rule: a scan-class table with no commit-time column is rescanned whole; P28 asserts it. Name the envelope's `correlation_id` in the handler. |
| FB9-11 | Minor | Capacity after cache removal | "Peak transactions per agent… about 30/s" (P §0.4 l.72); pool of 6 (l.238); in-flight cap 24 (l.256) | Every broker read is now a data-service transaction (T §5.6 l.727), at up to 50/s sustained, burst 200, 32 concurrent per agent (T §5.9). That exceeds the in-flight cap. A cold `npm ci` on four slots draws `429 agent_busy` and competes with Session appends. `egress_log` read rows are in no growth figure. [INFERENCE on request counts] | Add broker authorisations and `egress_log` rows to §0.4 and to RM criterion 3. Say what the broker returns on `429`. Reconcile 32 against 24. |
| FB9-12 | Minor | Version counters across a rewind | "`ao deploy --plan` refuses to overwrite an agent's version that is newer than the file's base version" (T §3.9 l.538) | [INFERENCE: assumes versions are integers that rewind with the agent database] After a restore or import the counter rewinds. A new `always_allow` reuses a number the file already claims as its base. The next deploy sees nothing newer and drops the addition unlisted. Fail-safe (the effect asks again), but the stated protection is bypassed. `fields_schema` IDs (R §3.3) can rewind the same way. | Compare by content hash, or qualify the version with the cursor generation. |
| FB9-13 | Minor | Residue | See §5, items 4 to 12 | Stale text invites building removed machinery or failing RM exit criterion 1. | Apply the edits in §5. Add `agent_key` to the secret inventories (O §3.7, P §4.4) with its custody and rotation rule. |
| FB9-14 | Minor | Redaction collateral | "Every erasure kind holds the agent and cancels its Runs" (M MEM-9.1; R §3.6) | Redacting one entry ends every running Run of the agent, up to 100 parked Runs and every blocked item, some with `effects_unknown`. The operator gets no count beforehand. | `ao delete --session` and redact print the Runs they will cancel and ask for confirmation (`--plan`). |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB9-S01 | Simplify-Low | `work_items.erasure_fenced`, the `409 erasure_fenced` code, invariant I11 and the flag checks in the write guard, Result write, journal start, Memory hydration and broker authorise (E §3.1, §3.4 l.493, l.554; M MEM-4.1; T §3.6, §5.6) | Gate S6. The hold transaction already makes every Run terminal, bumps the epoch, closes the binding and releases the Session lock, under the same row lock. Every later write fails `stale-epoch`. | The Harness logs `stale-epoch` instead of a distinct code; its reaction is already identical (E §3.4). | Low |
| FB9-S02 | Simplify-Medium (visible) | The `erasure` callback kind and delivery kind, their `grants.yaml` block, the re-send-after-restore rule and C28b (R §4.1 l.467, §8.3; P §3.5, §6.3, §6.4) | R29. Receivers learn which Results to erase from `ao.result.erased`. The payload carries no subject, and its one machine consumer, O8's wait for `erasure.completed`, was removed in round 8. An operator `alert` event on the `events` callback covers the notice. | An orchestrator that paused flows on `erasure.requested` uses the alert event instead. | Low |
| FB9-S03 | Simplify-Low | The forced `CHECKPOINT` at every data-service start, in restore step 1 and in `ao upgrade finish`, and the control role's `pg_checkpoint` membership (P §5.3, §5.6, §5.10). Read the timeline from `pg_walfile_name(pg_current_wal_lsn())`. | Restore detection. Verified in `xlogfuncs.c` (PG 18): the function uses `GetWALInsertionTimeLine()` and errors during recovery, so it returns the post-promotion timeline with no checkpoint. | Parses eight hex digits of a file name. Default `EXECUTE` privilege not checked. | Low |
| FB9-S04 | Simplify-Low | Replace-on-erasure for `session_key` and thread-scope keys (P §6.1 l.729). Store them as the keyed hash from the start, as `correlations` does. | Keyed threads still resolve. The key column needs no scan handler and no two-form lookup; the current text does not say how a lookup finds an unreplaced key. | Operators list threads by hash, or by hashing a key they know. | Low |
| FB9-S05 | Simplify-Low | The storm breaker (O §5.7 item 3 l.627; T §2.6; R §9.7) | Operators are not flooded: `max_parked_runs` (100, 20 per source), `questions.max_open`, the per-Run effect quota and an alert on request rate bound it. Undeclared tools no longer raise requests. | Up to 20 open requests for one tool per source before denial, not 10. | Low |

## 4. Detail: FB9-01

**What the design says.** `area.reset` tasks are created once, at the close of the first review, for every slot of every agent (M l.759; P §6.2 step 3). The hold creates `scratch.wipe` only (P step 4; E §3.4). The loop ends when a review closes clean, every one of those tasks is acknowledged, and the fixed wait set has ended (M l.764–767). The safety argument is that a Run claimed later binds only reset copies and "any other source it copies from is scanned or its agent is held" (E l.510).

**Why the argument fails.** Areas are not only mirrors of upstream. Runs commit and write in them: `git_push` takes a `cwd` "in an area or in scratch" (T §3.5, §3.6), and a pending push is bundled from an area clone (E §6.8). Holding an agent does not reset its areas.

**Scenario A (later-pass hold).** This is P15's own case.
1. Pass 1 confirms hits on A. The first review closes; C's slots are reset and acknowledged within minutes.
2. During the review, A's Result reached C through the orchestrator. C's Run applies the patch in `repos/main` and commits; the subject's name is now in C's area clone.
3. Pass 2 finds the Trigger payload in C's database. The operator confirms. C is held: Runs cancelled, scratch wiped, database purged.
4. No task resets C's areas again. Pass 3 closes clean. The erasure is `complete`; the commit stays in C's area for as long as the slot lives.

**Scenario B (wait-set Run on an unheld agent).**
1. Run R on agent D is in the wait set. It copied pre-reset area content into scratch, the case S7 names.
2. A routine deploy drains the Harness. R is `resumable`, its slot `Held`. `area.reset` runs on the Held slot and "leaves scratch untouched" (E §2.7 l.346).
3. R resumes in the same slot and writes from scratch into the now-reset area. A parked R does the same from its stash in whichever slot it lands on (E §6.8).
4. R ends. The wait set is satisfied, every task is acknowledged, and the next review is clean. `complete`.

The stash scan does not reliably catch B: git objects in a stash are zlib-compressed, and a Held slot has no stash at all.

**Same root, smaller case.** A redaction or `--session` erasure holds its agent but resets no area, though the erased Session's Runs wrote there.

**What breaks.** R29 and gate S7 ("subject text that survives finalisation on any agent" = 0). The residue is not in the boundary table of P §6.5, which covers only refills from upstream.

**Fix.**
1. The hold transaction of every erasure kind creates `area.reset` for every slot of the held agent, beside `scratch.wipe`. The slots are not `Bound` after the cancel, so the tasks run at once.
2. When a wait-set Run unbinds in any mode, ends, or is force-cancelled, create `area.reset` for the slot it leaves.
3. The end condition requires these acknowledged, which it already does for "every `area.reset` task".
4. Reword "areas mirror upstream sources" in G, P §6.5 and ADR-0020: areas also hold what Runs wrote.

Cost: extra re-clones on held agents and on slots used by wait-set Runs. The capacity model item (RM criterion 3) should count them.

## 5. Internal contradictions

1. **Scan scope.** M MEM-9.7 step 1, ADR-0011 and RM M7 say the pass scans "every agent that has no hold". P §6.2 step 2 says one job per registered agent in any state (FB9-02).
2. **Challenge replay.** RM M1 scenario 5 refuses "a replayed… challenge". R §8.1 and P §4.2 say a signed answer is not single-use for its 60 seconds.
3. **Import replay.** P §5.7 step 8 says every erasure is finalised at import. P §6.2 step 1, P15 and P26 let an erasure be requested during an import, with its request E-record written first (FB9-09).
4. **Schedules only from `agent.yaml`.** G "Extension", architecture "Scheduling" and M-7 say so. M MEM-8.3 lets an approved Run-proposed Objective carry a review schedule, and data-store-requirements §5 names both sources.
5. **Blocked items.** R §3.1 l.274: `blocked` "is never failed automatically" and ends "only by an operator". R §3.6 and E §3.4: an erasure hold ends it `failed/erased`.
6. **Tool subprocesses.** O §2.6 l.366: "remaining tool subprocesses are killed (process group)". E §3.4 and AGENTS.md: the Harness sweeps its slots and runs no tool subprocess.
7. **Storage fake.** E §1.10 l.256 cites "the storage fake… in TD-21". TD-21: "There is no in-memory storage fake".
8. **Operator token claims.** P §4.2 lists `sub`, `aud`, `jti`, `exp`, `rg`. R §8.1 says the token names the principal and key ID.
9. **Retired term in live use.** RM exit criterion 1 lists `erasure_hold` as retired. `agent_state.erasure_hold` (E §3.1) and `409 erasure_hold` (M MEM-9.3 l.691) are live, so the literal search cannot pass.
10. **Storm breaker against initial volume.** O §5.7 denies a tool for 60 minutes after 10 requests in 10 minutes. T §8.1 and §8.4 expect every push of every Run to ask at first, and E §4.8 gives about 9.5 Runs per 10 minutes at `S = 4`. The load test's "always allow once" state would trip it.
11. **`callbacks` placement.** R §3.5 lists `callbacks` in the agent-database model and calls `bound_callbacks()` inside the terminal transaction. P §1.4 step 8 and §5.7 step 7 place callbacks in `ao_control`.
12. **Small residue.** R §3.1 and E §4.4 still speak of "internal items" beyond schedule firings. `AO_TOKEN` (R §11) is a leftover of the long-lived token. `ao egress export` (T §3.9) is in no command table.

## 6. What could not be verified

- **Docker `isolated` gateway mode** on Engine 28 and on Docker Desktop: not re-read this round; still an M0.5 spike item.
- **Hold-transaction duration** for a large confirmed set against `max_txn_seconds` (120 s, never overridden): no figure exists. It needs a measurement at, say, 50,000 confirmed rows.
- **Default `EXECUTE` privilege** on `pg_walfile_name` and `pg_current_wal_lsn` for the control role (FB9-S03): not checked against the catalog.
- **Whether a pass may start while a previous pass's holds remain.** The step order implies not; nothing states it. FB9-02 is certain only for redaction and `--session` holds.
- **`agent_key` custody.** The correlation and fingerprint HMAC key appears in no secret inventory, so I could not tell whether it travels with a bundle or survives a rotation.
- **Request counts behind FB9-11** are my estimate; the capacity model has to supply them.
- **`pg_textsearch`, n8n and Standard Webhooks claims** were not rechecked this round beyond confirming the extension and its packaging exist.
- **Skipped on purpose:** `docs/vision.md` and the research files other than `data-store-requirements.md`; they are not in the authoritative list.