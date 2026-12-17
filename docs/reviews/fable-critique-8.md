# Round-8 adversarial review (FB8)

Abbreviations: A = architecture.md, P = data-platform.md, E = execution.md, M = memory.md, O = operations.md, R = orchestration-and-operators.md, T = trust-and-egress.md, G = GLOSSARY.md, DSR = data-store-requirements.md. Line numbers are from the current files.

## 1. Verdict

**Not closed: 2 Major faults, 0 Critical, 0 Simplify-High.** Both Majors sit in round-7 mechanisms and both have small fixes.

- **FB8-01:** the erasure loop's end condition lets a live scratch copy of a pre-reset area survive `complete`. The round-7 fix for CX7-01 is incomplete.
- **FB8-02:** moving egress config versions into the agent database (FB7-11) means a per-agent import now silently restores old egress policy, tool declarations and prices. Nothing forces a redeploy before `ao recovery open`.

What I checked and found sound:

- **Correlation ID on every Trigger.** Consistent across G, A, R §2, ADR-0019 and the roadmap. Uncorrelated internal items keep defined paths (crash limit, `erased` → `cancelled`).
- **Single `erased` reason with `effects_unknown`.** Consistent in E §3.4, R §3.1/§3.2/§3.6 and O §1.14.
- **One recovery flag.** E §3.1, §4.1, §5.1 and P §5.3/§5.6/§5.7 agree; the claim refuses and start-up never writes it. One ordering gap is FB8-09.
- **`slot_tasks` in the agent database.** Both "one transaction" claims (acknowledgement with identity; cancel with `scratch.wipe`) now hold in a single database.
- **Recovery marker after pending approved calls.** E §5.4 gives an executable order that respects I8.
- **Staged reads as fence inputs.** M MEM-3, MEM-9.3 and gate S6 agree.
- **`effect_unshaped`.** Consistent across T §2.5, §3.8, §3.9 and §8.1.
- **Lock order.** E §3.4, M MEM-9.3 and R §3.5 agree.
- **Dangling terms.** No live use of run directory, `trust_ceiling`, coalescing fields, `erased_input` or `erasure_hold` as a reason; the leftovers are in FB8-14.
- **`transaction_timeout`.** The documented behaviour matches the PostgreSQL 18 docs. I read PostgreSQL 17 `xact.c`; the derived bound has one caveat (FB8-08).

I did not read `codex-critique-8.md`.

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB8-01 | **Major** | Erasure end condition | M MEM-9.7 l.764–767; P §6.2 step 6 (l.745); E §2.7 l.348 ("the end condition waits for it"); E §10.3 l.975–976 | A Run starts after cutoff 1, copies pre-reset area content into scratch, and ends up `Held`. The `area.reset` runs on the Held slot and leaves scratch untouched. Pass 2 finds nothing and the erasure completes with the subject's file still in live scratch. Detail in §4. | Add to the wait set every Run that was non-terminal when the `area.reset` tasks were created (the first review's close). Better: make that the only wait set (FB8-S01). Add the case to P15 and S7. |
| FB8-02 | **Major** | Import, egress config | T §3.9 l.535–536 ("the safe direction"); P §5.7 steps 6–7 (l.666–667); P §5.6 Open (l.645) | An operator removes an `auto_effects` entry after an incident, then imports a pre-incident bundle. The bundle's `egress_config_versions` becomes current and the removed effect passes without approval again. Detail in §4. | Import excludes deploy-loaded tables, or ends with the `ao deploy` registration steps. Make "policy re-applied since the restore or import" a precondition of `ao recovery open`, and put the diff in the recovery report. |
| FB8-03 | Minor | Operator keys, restore | P §4.2 l.466 ("ledger first"); P §5.4 S classes (l.600); P §5.9 l.685 ("all security state"); R §10 l.1088 | A fleet restore to a point before `ao operator key remove`, `disable` or a role downgrade brings the `principal_keys` or `principal_roles` row back. The ledger records the revoked tokens, which restore invalidates anyway. The removed key can sign in again. Needs a restore target before the removal and reach to the operator listener. | Name S-records `key_removed`, `principal_disabled` and `role_reduced`, keyed by key or principal ID. Replay deletes or demotes. Add to P10. |
| FB8-04 | Minor | Cancelled erasure replay (FB7-07 fix) | P §5.4 l.607 ("`cancelled` and no content keys… replay skips"); P §6.2 step 6 ("hits already purged stay purged") | An admin cancels during pass 2 after pass 1 purged confirmed hits. A later import from an older bundle, or a restore to an earlier point, skips the cancelled record. The purged content returns with no record. M MEM-9.4 l.722 says tombstone rows are ledgered, which contradicts P §5.4 "nothing else is ledgered". | The `cancelled` finalisation record carries the content keys of every pass already purged, and replay applies them. Settle the contradiction in favour of P §5.4. |
| FB8-05 | Minor | Import and erasure exclusion (FB7-16 fix) | P §5.7 ("refused while any erasure is unfinalised") | The exclusion is one-way. An erasure requested during a two-hour import scans a half-loaded database. `pg_restore` writes rows with old timestamps under the owner role, so later passes (row time ≥ previous cutoff) never see them. Separately, the agent stays `active` with a stale `db_uuid` during import, so a running Harness trips the L3 guard and pages `ao_routing_violation` (P §4.5). | Add an `importing` agent state: requests get 503, and an erasure does not start (or rescans that agent whole) until the import ends. |
| FB8-06 | Minor | Loop termination, O8 | M l.764 and P l.745 ("a pass that finds nothing"); R §7.2 O8 (l.662); R §3.2 | (a) "Finds nothing" does not say candidates or confirmed hits. Read literally, a common alias never terminates. (b) A subject still present upstream (a commit author) produces confirmed hits every pass. Each pass holds agents and cancels all their Runs, and cancel is the only exit. (c) O8 pairs a Result with "the erasure that cancelled it", but the Result carries no `erasure_id`. Redaction and `--session` also end Runs `erased` and no completion event is specified for them. (d) With no force-cancel, completion can wait up to 7 days for a parked Run, so retries of cancelled work stall that long. | Define the end as "review closes with no confirmed hit". Put `erasure_id` on `erased` Results. Take FB8-S03. Document the upstream-source case. |
| FB8-07 | Minor | Loop liveness | P §1.4 retire (l.172); P §6.2 step 9; P §1.8 | `ao agent retire` does not end the agent's non-terminal items, though it deletes their volumes. With no hit on that agent, the end condition never holds until the database is dropped 30 days later. A deploy that removes a slot leaves its open `area.reset` task unacknowledgeable. `--force-cancel` cancels the wait set platform-wide only. | Retire cancels non-terminal items with Results. Deploy closes tasks of removed slots and areas. Add `--force-cancel --agent`. |
| FB8-08 | Minor | Cutoff margin (FB7-08 fix) | P §2.5 l.319 ("bounds how long after its start a transaction can commit"); M MEM-9.4 l.699 | Verified in PostgreSQL 17 `xact.c`: the timeout is disabled before `RecordTransactionCommit()`, which does the WAL flush. A transaction near the limit with a slow flush becomes visible after the scan passed, with a row time older than the next pass's lower bound. Synchronous replication (Later) makes the wait unbounded. | Subtract an explicit commit slack as well, and state the bound as "start to commit start". Revisit before any synchronous replica. |
| FB8-09 | Minor | Restore detection, one flag | P §5.6 l.627 ("compares… then records the current value") | The flag is now set per agent database, and the baseline timeline lives in `ao_control`. If the baseline is recorded first and the service dies mid-loop, the next start sees no difference and the remaining agents open without recovery mode. The order is not stated; this is [INFERENCE] from the sentence order. | Set `mode='recovery'` on every agent and mint generations first, both idempotent. Record the timeline last. Inject the crash in P14. |
| FB8-10 | Minor | Operator sign-in | R §8.1 l.768–769; P §4.2 l.458; P §4.7 l.518; O §3.6 | (a) The signed message has a version tag, listener name, challenge and key ID, but no platform ID. A key registered on two platforms can be relayed: a hostile staging listener forwards production's challenge. (b) The 8-hour token has `secret_sha256 NULL`, yet "15-minute access tokens are issued within it" through an exchange that presents a secret. No verification path is defined. (c) The challenge route writes a control-database row without authentication. Rate-limiting "per key ID" lets anyone who reaches the listener lock out a known admin key. | Sign the platform ID. Define the exchange or take FB8-S04. Rate-limit by source only, or use stateless challenges. |
| FB8-11 | Minor | Erasure inventory | P §6.1 l.718–730; R §3.2 erased form; R §10 `audit_events.correlation_id`; O §6.2 l.659 | (a) The erased Result form and audit rows keep the caller-chosen `correlation_id` in plain text. (b) O §6.2 says a thread key "can be an email address", but the Session key and `memory_scopes.key` have no inventory row. (c) Blobs the scan cannot read are listed in the coverage report only (M l.701) and are not in the P §6.5 boundary. | Keep only the keyed hash after erasure; lookup already hashes. Add key columns to the inventory, or state that IDs and keys must be opaque. Add unreadable blobs to §6.5 or require a disposition before `complete`. |
| FB8-12 | Minor | Dangling feature | G l.26 ("runtime follow-ups"); T §4.3 l.585; P §3.4 l.409; E §1.1 l.60 ("schedule tools") | No spec defines a follow-up or schedule tool, its API, caps or source. R10 says the Harness can submit no Trigger. A Run-created schedule would schedule future Runs and spend, which is the stated reason a Run-created Objective needs approval (M MEM-8.3). | Remove them from v1 text (FB8-S05), or specify them under the Objective-proposal rule. |
| FB8-13 | Minor | Area population | E §2.8 l.358–360; E §4.7 | "The claim does not choose a slot with an open population job" conflicts with "the slot stays selectable with an empty copy". Population shares `max_concurrent_maintenance = 1` with extraction. After an erasure, an agent's slots refill one at a time and extraction waits behind multi-GiB clones. `populate` is missing from the closed schema in A. | Define "open" as running. Give population its own pool of one. Add `populate` to A. |
| FB8-14 | Minor | Residue | See §5 | Stale text invites building removed machinery. | Apply the edits in §5. |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB8-S01 | Simplify-Medium | Replace the rolling wait set ("Runs non-terminal at the previous cutoff", re-evaluated each pass) with one fixed set: Runs non-terminal when the `area.reset` tasks were created. | R29. A Run bound after that binds only reset copies; any other source it copies from is scanned, or its agent is held. Fixes FB8-01. Each extra pass no longer adds up to 7 days of waiting. | None I can construct within the design's own model. | Low |
| FB8-S02 | Simplify-Medium (visible) | Use the hold for redaction and `--session` erasure too. Drop fencing by read intersection, staged IDs as fence inputs, the re-check at `tool_result` accept and per-batch second-order fencing. Keep `origin.items` and staging for cascade masking. | Gate S6: no Run served erased content writes afterwards, because none survives the hold. M MEM-9.3 already says subject erasure "does not depend on the fence". | A redaction cancels every non-terminal Run of that agent, not only those served the entry. | Medium |
| FB8-S03 | Simplify-Low (visible) | Drop O8's wait for `ao.erasure.completed`. An `erased` item may be retried at once; a held agent queues it. | One Result per ID. Confirmed content is purged before the hold lifts. | A retry may be cancelled again by a later pass. | Low |
| FB8-S04 | Simplify-Low | The 8-hour operator token tier: credential rows of kind `operator`, `ao operator token list/revoke` and the `login_challenges` table. The CLI signs a stateless challenge for each 15-minute token. | Individual accountability by principal and key ID. Key removal revokes at once. | A keychain prompt per token on some systems. The SSO seam moves. | Low |
| FB8-S05 | Simplify-Low | "Runtime follow-ups", "runtime schedule firings" and "schedule tools" in v1 text. | The Software Factory routes every next step through the orchestrator. | An agent cannot defer its own work. | Low |

## 4. Major findings in detail

### FB8-01: a Run bound to an un-reset area after the previous cutoff is never waited for

Verified against M MEM-9.7, P §6.2, E §1.4, §1.5, §2.7 and §6.8.

| Time | Event |
|---|---|
| t0 | Cutoff 1. Pass 1 scans every agent. |
| t1 | Run R starts on agent C and binds a slot whose area copy is still the original. A `bash cp` copies a file naming the subject into scratch. No subject text reaches the database. |
| t2 | R parks for a `git_push` approval. Its stash exceeds `max_stash_bytes` (256 MiB), so it keeps its slot `Held` with scratch intact (E l.853). A drain or provider-breaker release gives the same state (E l.176). |
| t3 | The first review closes and creates `area.reset` for every slot. The task runs on any slot that is not `Bound`, including a Held one, and "leaves scratch untouched" (E l.346). It is acknowledged. |
| t4 | Agents with hits are held and purged. Cutoff 2 is set. |

At t4 both conditions hold: every reset is acknowledged, and no Run from t0 is still live. R started at t1, so it is not in the set. Pass 2 finds nothing on C because scratch is never scanned. The erasure reports `complete`. R resumes on approval with the file.

The gap is reachable whenever pass 1 has hits, because the purge puts time between t3 and cutoff 2 for acknowledgements to arrive. A scan-opaque stash (a git bundle or packfile) is a second route with the same timing.

E §2.7 and E §10.3 both state that the erasure waits for such a Run. The formal end condition in M and P does not. P15's own scenario has C holding an area copy that contains the subject.

**Fix:** any Run that touched an un-reset copy was bound before t3. If it was terminal by t3, its scratch and stash are gone. Waiting for every Run non-terminal at t3 therefore closes the gap. FB8-S01 makes that the only wait set.

### FB8-02: a per-agent import restores old operator policy

Verified against P §1.4 step 8, P §5.7 and T §2.3/§3.9. That schedules and Objectives also live in the agent database is [INFERENCE].

Since round 7, an agent's egress config versions sit in its own database, alongside the tool declarations recorded as part of them. `price_versions` is per agent database too (O §1.3). An import restores the dump, discards only `slot_tasks` and `slot_areas`, and says the control database "is live and not rewound". Nothing discards or re-applies the policy tables.

T §3.9 covers one direction: additions made after the restore point are lost, so the effect asks again. The other direction is not covered. Anything the operator tightened after the bundle is loosened again:

- a removed `auto_effects` entry, destination or host;
- a narrowed or withdrawn tool declaration;
- a raised price.

`ao recovery open` checks the ledger replay, slot tasks and item dispositions (P l.645), not policy. The recovery report does not mention it. A fleet restore has the same gap for the control database, bounded by its restore point.

The trigger is realistic. A per-agent import is what an operator runs after an incident, usually just after tightening policy because of it.

**Fix:** treat deploy-loaded tables as derived from the operator's files, not agent data. Either leave them out of the bundle (the `-L` list already exists) or make the `ao deploy` registration steps the last import step. Gate `ao recovery open` on it for both restore kinds.

## 5. Internal contradictions

| # | Locations | Contradiction |
|---|---|---|
| 1 | E §2.7 l.348 and E §10.3 l.975–976 against M l.767 and P l.745 | "The end condition waits for" a Run bound when the task is created; the formal condition covers only Runs live at the previous cutoff (FB8-01). |
| 2 | M MEM-9.4 l.722 against P §5.4 l.607 | The ledger "receives the content-free erase, reject and tombstone rows" against "two E-records… nothing else is ledgered per erasure" (FB8-04). |
| 3 | P §5.3 step 5 against M MEM-9.4 | A stash is "an unscanned tar" against "stash blobs are read by their tar contents". |
| 4 | P §4.7 l.518 against P §4.2 and R §8.1 | "Token exchange (a secret for a 15-minute token) on every listener" against operator sign-in by signature for an 8-hour token with no stored secret (FB8-10). |
| 5 | P §4.1 l.444 against P §3.1 and R §12 | Operator path `/v1/agents/{agent_id}/…` against `/v1/operator/agents/{a}/…`. |
| 6 | T §4.2 l.576 against R §8.2 and O §3.6a | CI "uses an operator token with the deploy right" against three fixed roles, no deploy right, individuals only. How unattended `ao deploy` authenticates is undefined. |
| 7 | A l.99 against roadmap M8 and Later; R l.1331 | "Steering… is Later (M8)" against steering staying Later. R cites an "execution.md M8 note" that does not exist. |
| 8 | E §2.8 l.358 against l.360 | A slot with an open population job is not chosen, yet stays selectable after a failed one (FB8-13). |
| 9 | A "the one `agent.yaml` schema", closed, against E §2.1 and R §13 | `workspace.areas.*.populate` and `triggers.sources.cli` are missing. |
| 10 | DSR item 1 l.11 against R §6 | The Work item records a "ceiling"; R says it "has no column of its own". |
| 11 | P §6.2 step 4 l.743 against E l.511 | "The cancel reasons of MEM-9.7" against one reason. |
| 12 | E §6.5 against E §4.2 | Items "exempt from aging" against "No aging". |
| 13 | E §6.6 | "A user on a keyed thread who sends 'cancel that'" has no path in v1; cancel is `POST /v1/work/{cid}/cancel`. |
| 14 | T §4.7 step 3 against T §3.6 | A push to `main` gets "approval, rule 5", but the declared `git_push` rejects the branch by pattern and a `bash` push cannot obtain a permit. The outcome is a refusal. |

## 6. What could not be verified

- **Docker and client behaviour.** `gateway_mode_ipv4=isolated` on Engine 28 and Docker Desktop, runtime network attach, secrets-directory visibility, and the git, npm and pip adapter behaviours were not re-checked. The specs already tag them [INFERENCE] with named tests.
- **Third-party claims.** `pg_textsearch` deletion and compaction, the n8n, Kestra and Standard Webhooks facts, and provider billing statuses were not re-read this round.
- **FB8-08.** I read PostgreSQL 17 source only. I did not check 18 or 19, or measure flush stalls.
- **FB8-09.** The ordering fault depends on implementation order the spec does not fix.
- **FB8-02.** Whether schedules and Objectives live in the agent database is inferred from P §1.4 step 9.
- **FB8-01 frequency.** How often a parked coder Run exceeds `max_stash_bytes` depends on M0.5 sizing. The fault does not depend on it; the drain and breaker paths also leave a Held scratch.
- **Not read.** `docs/vision.md` and the research notes other than DSR are not in the authoritative list.