# Round 10 review (Fable): FB10

## 1. Verdict

**Not closed: no Critical faults, 2 Major faults, 12 Minor faults, no Simplify-High items.** Both Majors sit in round-9 fixes and each has a small repair.

- **FB10-01:** the restore-progress marker can skip every post-restore safety step after a Postgres major upgrade.
- **FB10-02:** an erasure that completes while an agent is `needs_import` is never applied to the bundle later imported.

**Coverage.** I read these in full: `review-brief.md`, `GLOSSARY.md`, `architecture.md`, `roadmap.md`, `data-platform.md`, `orchestration-and-operators.md`, the READMEs and `AGENTS.md`, and the ledger for rounds 8–9. In `operations.md` I skipped only the alert-rule YAML and §4.3–4.4. I read the other specs by section:

- `memory.md`: MEM-3, MEM-7 to MEM-10.
- `execution.md`: §2, §3.1–3.4, §4, §5.4–5.6, §6.4–6.8, §10.3.
- `trust-and-egress.md`: §3.6–3.10, §5.3–5.12, §9, §12.
- `technical-decisions.md`: TD-8 onward.
- ADRs 0011, 0018 and 0019.

I did not read the remaining sections of the three partly-read specs, the other ADRs, or `data-store-requirements.md`; I make no claims about them.

**What holds up among the round-9 changes** (checked against the text, and against Postgres source where marked):

| Round-9 change | Result |
|---|---|
| `deploy_current` for prices and egress | Sound. The foreign-key problem of CX9-01 is closed and a restored policy is never current. |
| Service-principal ownership of correlations, cancel and `results.read:own` | Sound and consistent across data-platform §4.2, orchestration §1.2/§2.5/§3.5, operations §3.6a and C36/P16. |
| `kid` check | Consistent in all four documents. |
| Removal of `erasure_fenced` | Clean. The hold makes Runs terminal and ownerless under the row lock, and `stale-epoch` covers every later write (execution §3.4, trust §3.6/§3.8/§5.6, MEM-9.3). |
| Area reset on every hold and on wait-set unbind | Correct. I traced it against the partial unique index on open tasks and found no gap. |
| Scan of every agent each pass; `input_erased` | Correct. |
| Timeline read without a forced checkpoint | Verified in `xlogfuncs.c` (REL_18): `pg_walfile_name` uses `GetWALInsertionTimeLine()` and errors only during recovery. Neither function is revoked from `PUBLIC` in `system_functions.sql`. |
| Broker capacity figures | Arithmetic is consistent: 65,000 transactions a day, 80/s peak, 8 of 24 in flight. |
| Removed terms (storm breaker, telemetry profiles, erasure callback kind, cutoff margin, forced checkpoint) | No live reference outside the roadmap's retired list and ADR alternatives. The one dangling dependency is FB10-09. |

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB10-01 | **Major** | Restore progress | "`restore_step` = 3; left as it is when the agent already carries that timeline" (data-platform §5.3 step 3 l.589, §5.6 l.634); "`ao upgrade finish` … mints nothing and rewinds nothing" (§5.10 step 4); "`ao recovery open` is refused until `restore_step` is 7" (l.597) | A restore on the old major leaves every agent at `(restore_timeline=2, restore_step=7)`. `pg_upgrade` resets the timeline to 1. The next restore produces timeline 2 again, so every agent "already carries that timeline" and steps 4–7 never run. See §4. | Write `restore_timeline`/`restore_step=3` unconditionally at detection, and clear both in `ao upgrade finish`. Or use FB10-S02. Add the case to P14/P25. |
| FB10-02 | **Major** | Erasure and `needs_import` | "It does not block an erasure (its erasure job has nothing to scan, and the replay of step 8 applies any erasure to the bundle when the import is run again)" (data-platform §5.7 step 1 l.668; P26 l.816) | Replay "applies a `complete` … erasure again by content key" and "never deletes what an operator did not confirm" (§5.4 l.614). An erasure completed while the agent had no database confirmed nothing for it, so the later import brings the subject's data back. See §4. | Record which agents each erasure scanned in the finalisation E-record. On import, reopen any finalised erasure that did not scan this agent, and refuse `ao recovery open` until it closes. Report the agent as an exclusion, not `done`. |
| FB10-03 | Minor | Deploy-loaded state | "Rows of any other version are history … nothing acts on them (… no schedule fires, no callback is bound …)" (data-platform §1.4 l.173); kinds `schedules`, `objectives`, `callbacks` | The rule fits immutable policy. These three kinds carry runtime state and live references that the text does not place: (a) a schedule's suspension, no-progress count and last fire (operations §1.14); (b) an `agent.yaml` Objective's status and checklist; (c) a callback's paused state and its pending deliveries. Read literally, a restore, import or routine deploy unsuspends a schedule, orphans checklist progress, and strands deliveries that §5.5 says are "re-sent". Separately, a Run-proposed Objective an operator ended after the restore point comes back active with its review schedule; it is neither deploy-loaded nor ledgered. | State that runtime state and references bind to the stable logical ID, and the version covers only the definition. Deliveries resolve the current callback at claim time. List Run-proposed Objectives in the recovery report. Or use FB10-S03. |
| FB10-04 | Minor | Service principals, ingress scopes | `ingress_grants(…, credential_id NULL, source_id NULL, …)` matched on "the authenticated credential" (data-platform §4.8); "`actor_id` is … else the credential's ID" (MEM-7.1) against "`actor_id` is the principal" (orchestration §2.3) | Round 9 moved ownership to the principal but left ingress scopes on the credential. An `ingress_scopes` entry keyed by `credential: n8n-coder` alone resolves to credential A's row. After the 90-day rotation, Triggers under B match no row, and Runs lose the `subject` scope with no error until the next deploy. The per-credential token bucket also doubles during overlap. [INFERENCE: how `credential:` resolves is not stated.] | Key `ingress_grants` and the intake bucket by `principal_id`. Correct MEM-7.1. Add a rotation case to C36. |
| FB10-05 | Minor | Erasure cutoff | "No timeout or margin is involved" (data-platform §6.2 step 2 l.750); "the exact point before which every write has committed" (ADR-0011) | A backend takes its statement timestamp when the message arrives and publishes `xact_start` only later, in `StartTransaction` (verified: `postgres.c`, `xact.c` l.2207–2213). A read between the two misses that transaction; its rows are stamped before the cutoff, commit after the snapshot, and no later pass scans them. The window is microseconds, but the claim is "exact". Two related gaps: `pg_stat_activity` is cached per reader transaction (`backend_status.c`), and P28 does not check that scan-class columns are insert-only. | Subtract a fixed few seconds from the cutoff and say what it covers. Read `pg_stat_activity` in a fresh transaction. Extend P28 to require insert-only content columns or a touched time column. |
| FB10-06 | Minor | Operator sign-in | "`ao login --server` records it on first use … so a relayed challenge is never signed" (data-platform §4.2; orchestration §8.1) | The pin is trust-on-first-use, and `ao keygen` makes one key pair per machine. Alice, admin on P, first logs in to a hostile or compromised Q. Q relays P's challenge. The CLI has no pin for Q, records P's ID and signs. Q holds a 15-minute admin token on P and can register its own key. | Refuse to pin a platform ID already pinned to another server. Print the ID for confirmation on first use. Alternatively generate one key pair per server. Add the first-use relay to C35a/P16. |
| FB10-07 | Minor | Ledger replay | "The latest state per key decides" (data-platform §5.9 l.693); S-classes include `key_removed`, `role_reduced` but no grant or key-add record (§5.4) | Alice is demoted in March and re-promoted in June; she is now the only admin. Any restore in September replays March's `role_reduced` and demotes her again. No admin can run `ao deploy` or `ao recovery open` without the host-level bootstrap. A key removed and re-registered is deleted the same way. | Ledger `role_granted` and `key_added` too, so the latest state really decides. Or apply a reduction only when the restored row predates the record. |
| FB10-08 | Minor | `agent_key` | "A restore needs it present" (operations §3.7 l.498, §7); "not rewound" (data-platform §4.4 l.499) | Nothing checks that the key present is the same key. After host loss, an escrow slip or a regenerated file starts cleanly. Every stored hash then misses: a retried Trigger gets `202` instead of `200` (duplicate Run and effects, R4 broken), `GET /v1/results/{cid}` is `404`, and keyed threads fork. [INFERENCE: whether `ao deploy` regenerates a missing file is not stated.] | Store a key-check value in `ao_control.agents` and in bundles. Answer `503` for an agent whose loaded key differs. Never generate a key where a check value exists. |
| FB10-09 | Minor | Dangling dependency (FB9-S02) | "The operator [learns of an erasure] through the operator alert event" (data-platform §6.3 l.761; orchestration §3.7; operations §10; trust §4.8, §12; ADR-0019) | Six places cite the event; none defines its name, trigger, payload or recipients. An erasure is platform-wide and `events` callbacks are per agent. Each pass also waits on an operator review with no stated notice that hits are ready, so a multi-hour scan can stall the loop unobserved. | Define it once beside `schedule.suspended` (operations §1.14): events for review ready, agent held and erasure complete, with recipients, plus a Prometheus rule for a review left waiting. |
| FB10-10 | Minor | Import | "Mark the agent `importing` … Then drop the agent's previous database" (data-platform §5.7 step 1) | The database is dropped before the bundle's hash manifest is checked or any restore pass runs. A corrupt bundle leaves the agent `needs_import` with no database. The only way back is route B, a full-cluster scratch restore from the WAL archive. | Verify the manifest before the drop. Better, FB10-S01. |
| FB10-11 | Minor | M1 scope | "Not in M1: … any rate limiter" (roadmap M1); "Not in M1: … limiter" (data-platform §1.7) | C35a (M1) asserts that the challenge route is rate-limited by source; roadmap scenario 5 omits it. Exit criterion 10 cannot be met as written. | Carve the challenge-route limit out of the exclusion, or move that clause of C35a to M3. |
| FB10-12 | Minor | Broker limits | "Concurrent connections, per slot: 8 → 429" (trust §5.9) | npm's default `maxsockets` is 15 (verified, npm config docs). A default `npm ci` exceeds the cap at once. npm documents retries for network failures and 5xx only, twice by default. `runner.env` sets the registry but not `maxsockets`. [INFERENCE on npm's behaviour under 429.] | Set `npm_config_maxsockets` to the cap in `runner.env`, or raise the cap to 16. Return `503` with `Retry-After`, as §5.6 already does for a busy data service. |
| FB10-13 | Minor | Erasure inventory | "No plaintext key is ever stored" (MEM-3); "stored only as keyed hashes … for every scope kind" (data-platform §6.1 l.735) | `agent_grants.runtime jsonb` and `ingress_grants.read_scopes` in `ao_control` hold `{kind: subject, key: …}` in plain form, in every retained version. Neither table is in the §6.1 inventory, so P28 fails as written, and a subject whose identifier is a scope key survives erasure there. | Add the grants tables to the inventory. Hash keys at load, or give them a clear-on-match handler and purge superseded versions. |
| FB10-14 | Minor | Stolen operator key | "Recovery after losing a key: an admin registers a new key … and removes the lost one" (orchestration §8.1); operations §3.8 covers agent secrets only | The `kid` check kills the thief's tokens. It does not remove a key or principal the thief registered before the removal. The procedure never says to look. | In §8.1 and §3.8: for a possibly stolen key, disable the principal, review key and principal additions since the exposure, then re-key. |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB10-S01 | Simplify-Medium (visible) | The `needs_import` state, the drop-first step and the special `--abort` semantics. Restore the bundle into a new database, switch `ao_control.agents.db_name` at step 7, and drop the old database after step 9. | Same agent, same platform; fail-closed `importing`; routing guard. Abort becomes "drop the new database". Closes FB10-10 and narrows FB10-02 to agents that truly have no database. | Two copies on disk during an import; the database name gains a suffix. | Low |
| FB10-S02 | Simplify-Low | `restore_timeline` and `restore_step`. Use one `restore_pending` flag set at detection and cleared after step 7; a resume reruns steps 4–7, all of which are stated idempotent. | Restore steps always run; `ao recovery open` is gated on the flag. Removes the keying that causes FB10-01. | A crash repeats the blob comparison. | Low |
| FB10-S03 | Simplify-Low | Three of the five `deploy_current` kinds. Keep pointers for the immutable kinds (`prices`, `egress`). Give schedules, `agent.yaml` Objectives and callbacks an `enabled` flag keyed by logical ID; restore and import clear it, registration sets it. | A restored policy is never current; references keep their IDs; runtime state survives. Closes FB10-03. | No per-version history for those three kinds; the audit diff covers it. | Low |
| FB10-S04 | Simplify-Low | Restore step 4 and the `rg` claim on operator tokens. The signing key is in memory and regenerated at every start (operations §2.6), and a restore always restarts the service. Principal state and `kid` are checked per request, and no re-enable exists. | Tokens die at restore; disabling is immediate. Keep the sentence about credentials issued after the restore point. | Must return with shared signing keys (replicas, Later). | Low |
| FB10-S05 | Simplify-Low | The P4 "stricter `full`" scrub pass at telemetry export (operations §4.2). With one profile, the allowlist admits only identifiers, enumerations, counts and references, capped at 256 characters. | Content never leaves through telemetry (§6.5). | An allowlisted attribute that later carries free text goes unscrubbed. | Low |
| FB10-S06 | Simplify-Low | The challenge round trip: its route, the server HMAC secret and its rate limit. The CLI sends one signed assertion (`ao-login/1`, pinned platform ID, listener, key ID, timestamp, nonce); the server checks ±60 s. | Stateless sign-in; binding to the platform ID; the same 60-second replay residual. | Depends on the operator's clock; a party with one-time signing access can post-date an assertion. | Low |

## 4. Detail: Major findings

There are no Critical findings and no Simplify-High items.

### FB10-01: restore progress collides with a timeline that `pg_upgrade` resets

**What the design says.** Progress is keyed on `restore_timeline`. Detection writes `restore_step = 3` "unless the agent already carries that timeline". Steps 4–7 run only for agents whose step is below 7. `ao recovery open` checks only that it is 7.

**External fact, verified.** `pg_upgrade.c` (REL_18, l.829–835) runs `pg_resetwal -l 00000001…` with the comment "use timeline 1 to match controldata and no WAL history file". A dump-and-restore upgrade starts from `initdb`, also timeline 1. The agent rows travel with the data, and `ao upgrade finish` does not touch them.

**Scenario.**
1. On major N a real restore runs. Every agent ends at `(restore_timeline=2, restore_step=7)`.
2. The platform upgrades per §5.10. The timeline is now 1; `ao upgrade finish` records baseline 1.
3. A later disaster needs a restore. Recovery promotes to timeline 2, since the new archive holds no history file.
4. Detection sees 2 ≠ 1 and sets recovery mode. Every agent "already carries" timeline 2, so its step stays 7.
5. Steps 4–7 run for nobody. The review list is empty and every open condition is vacuously true.
6. The operator runs `ao deploy` and `ao recovery open`.

**Consequence.** No ledger replay, no blob restore, no blocking of started items, no invalidation of approvals, no stash deletion and no area or scratch tasks. For a restore to an earlier point, that means:

- credentials revoked and operator keys removed after that point are valid again;
- erasures finalised after it are undone with no report;
- answered approvals can be consumed;
- Runs resume from stale state.

This is the failure the round-9 marker was added to prevent ("so a restore interrupted or done outside `ao restore` cannot open an agent early"). Here it also hits a restore run correctly through `ao restore`.

**Why the guard can simply go.** Detection runs only while the baseline differs from the live timeline. In the stated order (step 3 for every agent, then the baseline, then steps 4–7), no agent can have legitimate progress beyond step 3 at that moment. The "unless it already carries that timeline" clause therefore protects nothing.

### FB10-02: an erasure completed while an agent is `needs_import` never reaches its bundle

**What the design says.** `ao import --abort` leaves the agent `needs_import` so that erasures are not blocked (the FB9-09 fix). The text asserts that the import's replay will apply any such erasure to the bundle.

**Why that is false by the design's own rules.** A finalisation E-record carries the "confirmed content keys of every pass". Replay applies a `complete` erasure "by content key" and "never deletes what an operator did not confirm". It cannot scan, because the record "holds only HMAC tokens, not the alias text the scan matches". An agent with no database during the erasure contributed no keys.

**Scenario.**
1. Agent A's import fails; the operator aborts. A is `needs_import`.
2. An erasure for subject S runs on the other 19 agents and finalises `complete`.
3. A week later A is imported from a bundle taken before the erasure.
4. Step 8 replays the E-records. None carries a key for A, so nothing is purged.
5. A opens with S's Sessions, Facts, Results and blobs intact. The erasure was already reported complete.

**Also affected.**
- A retired agent whose database was dropped early ("unless an operator forces it") and later imported.
- A's slot volumes. Slot tasks live in the agent database, so no `area.reset` can be created for A during the erasure. That contradicts §1.8 and §6.2 step 8, under which an agent is `done` only when every volume in its inventory is accounted for. Import step 6 resets the volumes before any Run, but the completion report is already wrong.
- The path from `needs_import` to `retired` is undefined: retirement needs the database to cancel items and export.

**Fix shape.** The finalisation record lists the agents scanned and their cutoffs. Import and restore replay treat a finalised erasure that did not scan this agent as pending for this agent: selectors are re-entered with `ao delete --resume`, then scan, review and purge run before `ao recovery open`. The erasure reports such agents as exclusions, and §6.5 names the boundary.

## 5. Internal contradictions

1. **`needs_import` against completion.** Data-platform §5.7 step 1 and P26 say `needs_import` "does not block an erasure". §1.8 and §6.2 step 8 say an erasure is not `complete` while any agent has a volume unaccounted for (FB10-02).
2. **History rows against re-sent deliveries.** Data-platform §1.4 says nothing acts on history rows and "no callback is bound". §5.5 says a restored pending delivery "is re-sent", and R3 says delivery is unconditional (FB10-03).
3. **`actor_id`.** MEM-7.1 says it is "the credential's ID"; orchestration §2.3 says it is the service principal. Data-platform §4.8 keys `ingress_grants` by `credential_id` while §4.2 says the principal owns work (FB10-04).
4. **`memory_scopes.key`.** Data-platform §6.1 classes it content-free: "nothing is replaced at erasure". MEM-9.4 treats `memory_scopes` as scan-class, rescanned whole, where "a confirmed match deletes the scope's items".
5. **Rescanned-whole list.** Data-platform §6.1/§6.2 name `human_requests` and Objective checklists. MEM-9.4 adds `memory_scopes`, `entity_aliases` and the `work_items` envelope's `correlation_id`.
6. **M1 rate limiting.** Roadmap M1 and data-platform §1.7 exclude any limiter; C35a (M1) and data-platform §3.1 require one on the challenge route (FB10-11).
7. **Challenge contents.** Data-platform §4.2 gives `{platform_id, key_id, issued_at, nonce}`; orchestration §8.1 adds the listener name. The same §4.2 paragraph states the token claim list twice with different glosses of `kid`.
8. **Deploy-loaded list.** Data-platform §1.4 includes Objectives as a kind. Architecture (Backup and restore row), ADR-0018 and operations §7 omit them.
9. **Hold exit.** Execution §6.4 says a cancel by erasure hold makes the item `cancelled`. Execution §3.4 and orchestration §3.1 say a correlated item ends `failed/erased`.
10. **ADR-0011 "exact point"** against the publication race of FB10-05.
11. **O8 wording** (orchestration §7.2). The clause after the colon ("the item's own payload was erased, so resubmitting it would bring the subject back") explains the excluded case but reads as the reason for retrying.
12. **Commit-time column.** Data-platform §6.1 and P28 call it a "commit-time column"; §6.2 says a row's time is the start of its transaction. Postgres has no commit-time column without `track_commit_timestamp`.
13. **Broker secrets.** `deploy/docker/README.md` says effect credentials live in "the broker's Docker secrets". Operations §3.3 says shared services mount a secrets directory and deliberately not Compose secrets.
14. **Slot-task alert.** Execution §2.7 alerts on a task open longer than 15 minutes. The same section says an `area.reset` on a `Bound` slot waits for the Run to end, up to 30 minutes, so every erasure raises it on busy agents.

## 6. What could not be verified

- **FB10-01, upgrade path.** Verified for `pg_upgrade` in REL_18 source. The dump-and-restore path (timeline 1 after `initdb`) is standard behaviour I did not test. A CloudNativePG failover also raises the timeline with no rewind and would trip detection as a false restore; high availability is Later and undefined, so I raise no finding.
- **FB10-05, likelihood.** The ordering is verified in source. I did not measure how often it occurs, or whether psycopg's pipeline mode widens it. It needs a fault-injection test that pauses a backend between timestamp capture and `StartTransaction`.
- **FB10-04 and FB10-08** rest on behaviour the specs leave unstated: how `ao deploy` resolves `credential:` in `ingress_scopes`, and whether it regenerates a missing `agent_key`. Either answer needs a sentence in the spec.
- **FB10-12.** The npm defaults are verified from the npm documentation. Whether its fetch layer retries a 429 in practice was not tested (T9 or the broker spike can settle it).
- **FB10-06** assumes a hostile platform can reach the victim platform's operator listener, which is loopback or VPN-bound. That is deployment-specific.
- **Not re-verified this round:** the n8n, Kestra, Standard Webhooks, Docker Compose and CloudNativePG facts in each spec's "external facts" section, and capacity numbers marked as proposals.