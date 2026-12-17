## 1. Verdict

**Not ready to close: 0 Critical, 5 Major, 4 Minor. No Simplify-High items.**

Several round-6 changes are correct as written:

- Cursor-generation-aware runner registration removes the restored-incarnation lockout.
- Restore tasks can clean Held slots without abandoning their blocked Work items.
- Claim-time recovery-mode checks prevent Harness startup from reopening an agent.
- Same-agent, same-platform import removes the unsupported identity/ledger-transfer problem.
- Flat `external` Run writes remove unnecessary trust bookkeeping.
- `ao inspect` has principal authentication, audit-before-content and terminal-safe rendering.
- Schedule suspension now produces an operator alert rather than an invalid Human request.

The remaining Majors concern erasure coverage, deferred read recording, source cascades, recovery ordering and operator authentication.

**Evidence convention:** cited contracts were verified in the repository. All failure traces below are **[INFERENCE]**, not observed runtime failures.

Abbreviations, all under `docs/design/`: **E** execution.md; **P** data-platform.md; **M** memory.md; **O** operations.md; **R** orchestration-and-operators.md; **T** trust-and-egress.md.

## 2. Findings

| ID | Severity | Area | Claim attacked / location | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX7-01** | **Major** | Workspace erasure | M **MEM-9.4, MEM-9.7 steps 1–3**; E **§2.7, §10.3**; P **§6.2** | An agent copies subject data from an area into scratch without printing it. Its database has no subject hit, so it is not cancelled. It parks while retaining a Held slot. The platform-wide `area.reset` leaves its scratch untouched, yet erasure can finish. | Cover **all unscanned scratch and stashes**, not merely all areas. Cancel and wipe the potentially affected Runs, or establish sound absence through inspection. Database absence cannot establish workspace absence. |
| **CX7-02** | **Major** | Erasure fence | M **MEM-3 Read recording, MEM-9.3** | An Extension reads another Session’s entry. Its ID is staged until the tool returns. Redaction commits during that interval; the fence searches Session `origin.items`, finds no record of this Run’s read, and leaves it running. The tool subsequently returns the erased text and the Run publishes it. | Make staged reads authoritative fence inputs immediately, under the same read/erasure locks. Reject completion from a tool whose staged inputs were revoked; do not wait for `tool_result` to establish consumption. |
| **CX7-03** | **Major** | Deletion cascade | M **MEM-9.5, Purge** versus **MEM-1.2 S2** and **MEM-9.1** | A derived Fact contains sensitive information from entry A and incidental context from B. Redacting A marks the Fact `deleting`, but the purge deletes only Facts “whose only sources are tombstoned.” B prevents deletion, leaving the sensitive bytes retained—or preventing completion indefinitely. | For erasure/redaction, remove every derived item intersecting the erased source, or regenerate it exclusively from surviving evidence before making it visible. Keep “only sources” semantics separate from reversible suppression. |
| **CX7-04** | **Major** | Recovery ordering | E **§5.4** versus **§6.2 I8**, **§3.4** | One assistant turn has two approved calls. Call A starts; the Harness crashes before B starts. Recovery closes interrupted A and correctly preserves unstarted B, but then must append the recovery marker before claiming `running`. I8 rejects that marker while B’s `tool_use` remains unresolved. | Defer the Session recovery marker until pending approved calls have results, or keep recovery metadata outside the Session until then. Define an executable ordering that preserves both approved-but-unstarted calls and I8. |
| **CX7-05** | **Major** | Operator authentication | R **§8.1, §11**, **§17 SSO**; O **§3.6a, §3.7** | The bootstrap administrator’s eight-hour token expires. `ao login` promises another token, but no authentication proof, enrollment mechanism or expired-token recovery path is specified. SSO is Later. Secure re-login requires inventing a new authority mechanism. | Specify the v1 authenticator and issuance protocol: enrollment, proof of identity, re-login after expiry, revocation and recovery. Alternatively, explicitly make login import a token issued through a documented host-authorized procedure. |
| **CX7-06** | Minor | Cross-database acknowledgement | E **§2.7**; P **§1.8** | Slot-task acknowledgement is required to record completion and the new workspace identity in one transaction. Tasks live in `ao_control`; `slot_areas` lives in the agent database. Two ordinary commits introduce a crash gap. | Collocate per-agent tasks and identities, or specify an idempotent cross-database acknowledgement protocol. See CX7-S2. |
| **CX7-07** | Minor | Upgrade residue | R **§4.6 Cursors**, **§14 C25** versus P **§5.10** | A conforming major upgrade preserves generations, but R still says it mints one and C25 requires the old cursor to become stale. Implementation cannot satisfy both specifications. | Remove major upgrades from the minting sentence and C25; assert cursor continuity across upgrades. |
| **CX7-08** | Minor | Removed trust machinery | M **MEM-8.1 `origin.trust_at_ingress` comment**; R **§2.3 closing paragraph** versus T **§1.2, §1.4** | The provenance schema still describes Harness-stamped tool trust under operator-configured per-tool result trust; R still describes source/ceiling-derived Fact trust. These invite implementation of the removed derivation alongside the flat rule. | Delete those obsolete stamping and derivation instructions. State that the service stamps Run-produced content `external`; retain the ingress ceiling only for Trigger input. |
| **CX7-09** | Minor | Delta-only hold release | M **MEM-9.7 steps 3–5**; P **§6.2 steps 4–6** | An agent joins the held set solely because of an unconfirmed delta hit. It has no initially confirmed items and therefore no initial purge batch. “Clear when the last purge batch commits” supplies no release transition for it, although delta review must happen after the hold. | Define release as completion of the initial confirmed purge set, including an explicit empty-set release transaction. |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX7-S1** | **Simplify-Medium** | Remove optional **uncorrelated coalescing** and its extra acceptance branch. **Location:** R **§2.4–§2.5**, architecture **Intake** and `triggers.sources.*.coalesce`. | Durable intake, deduplication, bounded queues and the Software Factory’s correlated workflow remain. Nothing in the factory example uses coalescing. | More Work items and overload rejections during repetitive bursts. | Low: an optional intake transformation, with explicit merged-input semantics. |
| **CX7-S2** | **Simplify-Medium** | Move per-agent `slot_tasks` beside `slot_areas` in the agent database. Keep the platform volume inventory centrally. **Location:** P **§1.8**; E **§2.7**. | Desired-state cleanup, acknowledgements, restore-open gating and platform-wide erasure remain. Also resolves CX7-06 without distributed commit machinery. | The coordinator visits agent databases to inspect task status. It already does so for erasure. | Low: move central reporting later if measured query volume warrants it. |
| **CX7-S3** | **Simplify-Low** | Remove the external-only briefing share cap and separate packing policy; retain trust labels, quoting and one total retrieval budget. **Location:** T **§7.2**; M **MEM-12 `external_share`, `external_item_chars`**. | Sink gating and safe Memory rendering still hold. | External-derived notes may occupy more Context; ranking and the total budget must control usefulness. | Low: restore packing limits behind the renderer. |

The flat-trust change strengthens CX7-S3: virtually all learned Memory is now `external`, so the default 30% share is no longer a limit on an exceptional content class.

## 4. Detailed Major findings

### CX7-01 — Resetting every area still misses unscanned scratch

This is a flaw in the round-6 coverage fix, not a request to restore per-file area scanning.

A concrete sequence under **E §2.7** and **M MEM-9.7**:

1. Agent C clones a repository containing the subject.
2. A shell command copies a file into scratch without returning its contents.
3. C’s database scan and delta scan find no subject text.
4. C parks with an oversized stash, retaining its slot and scratch.
5. Erasure creates an `area.reset` task for C.
6. The task runs on the Held slot and explicitly leaves scratch untouched.
7. C acknowledges the area reset; its scratch still contains the subject.

No external-copy exclusion applies: this is a live runner workspace explicitly included in the erasure inventory.

The selective hold needs either sound scratch/stash coverage or conservative cancellation beyond agents with database hits.

### CX7-02 — Staging provenance postpones the security barrier

The staging addition fixes how a custom tool eventually acquires `origin.items`; it does not fix the interval before that entry exists.

**M MEM-9.3** fences Runs through Session entries citing revoked items. Its statement that serving and recording precede erasure is no longer sufficient for Extension reads: the authoritative Session record is deferred.

Use redaction of an entry in **another** Session for the counterexample. Subject erasure’s broad cancellation does not mask the problem, and the consuming Run’s own Session is not itself being erased.

The staged IDs must participate in the fence immediately. When the tool eventually returns, source revocation must also prevent its copied output from becoming new retained evidence.

The existing PostgreSQL locking primitive is appropriate: [`FOR SHARE` conflicts with updates](https://www.postgresql.org/docs/18/explicit-locking.html#LOCKING-ROWS). The missing piece is which read records the revoke transaction consults.

### CX7-03 — Surviving provenance is not proof of surviving content

**M MEM-9.5** uses an all-sources-tombstoned condition to delete derived Facts. That condition is insufficient for an item synthesized from several inputs.

For example:

- A supplies a customer’s sensitive diagnosis.
- B supplies the reporting period.
- F combines both and records both sources.
- The operator redacts A.

B cannot establish that F no longer contains A’s information. This case is especially relevant because **MEM-8.1** records the Context’s entries as `remember` sources; multiple source links are ordinary, not exceptional.

The revoke phase can hide F correctly while the physical purge still fails its guarantee. Do not conflate this with the explicit exception for self-contained operator edits, whose `edited_from` link is deliberately non-cascading.

### CX7-04 — Preserving an unstarted approval conflicts with the repair sequence

The problematic turn needs:

- A started call with supported downstream idempotency, so recovery need not block for operator reconciliation;
- another approved call that never started.

**E §5.4** rightly forbids inventing an interrupted result for the unstarted call. But its next required repair write is the recovery marker. **E §6.2 I8** permits only matching tool results until every outstanding `tool_use` is resolved.

There is no need to weaken the provider ordering rule. Anthropic’s [primary documentation](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls) confirms that results must immediately follow the tool-use message. Instead, separate recovery bookkeeping from when its explanatory Session text is appended.

### CX7-05 — Token validation is specified; human authentication is not

The design thoroughly specifies validation of an existing operator token. It does not specify how a person proves identity to obtain the next one.

Verified omissions across **R §8.1**, **R §11**, **O §3.6a–§3.7**:

- no v1 login authenticator or proof;
- no enrollment binding an authenticator to a principal;
- no issuance endpoint/protocol after token expiry;
- no recovery procedure when every administrator token has expired.

This is not solved by storing the eight-hour token in a keychain, nor by calling token resolution pluggable. SSO’s deferral makes a concrete non-SSO path necessary.

I am **not** claiming that an implementation accepts unauthenticated login. The finding is that the stated operator lifecycle cannot be implemented end to end without an additional security decision.

## 5. Internal contradictions

The actionable contradictions are counted above, not duplicated:

| Locations | Contradiction |
|---|---|
| M **MEM-3** versus **MEM-9.3** | Extension reads are staged until tool completion, while fencing assumes served reads are already discoverable through Session entries — CX7-02. |
| M **MEM-9.5** versus **MEM-1.2 S2** | Physical deletion promises no source residue, but mixed-source derived Facts are excluded by the purge condition — CX7-03. |
| E **§5.4** versus **§6.2 I8** | Recovery must append a marker while an approved, unstarted tool call remains unresolved — CX7-04. |
| E **§2.7** versus P **§1.8** | One acknowledgement transaction spans tables assigned to separate databases — CX7-06. |
| R **§4.6, C25** versus P **§5.10** | Major upgrades both preserve and replace the cursor generation — CX7-07. |
| M **MEM-8.1**, R **§2.3** versus T **§1.4** | Residual source/per-tool trust derivation conflicts with flat `external` Run writes — CX7-08. |

The removals of `import --as`, HTML viewing, question addressees, the document store, Session partitioning and attempts purging otherwise have coherent current replacements or explicit Later placement. I found no reason to restore them.

## 6. What could not be verified

- **No implementation guarantees were exercised.** The repository contains design documents and package scaffolding. No files were modified; no builds, tests, linters or benchmarks were run.
- Capacity, erasure duration, scan/REINDEX cost, retrieval quality and restore-time targets remain measurements for the specified spikes and drills.
- Docker Desktop isolation, reaper behavior under PID exhaustion, runtime network attachment, secrets-directory rescanning and provider proxy behavior still need their named runtime tests.
- Operator reauthentication cannot be verified until its v1 proof and issuance protocol are specified.

Primary-source checks confirmed the relevant [PostgreSQL database scope](https://www.postgresql.org/docs/18/ddl-schemas.html), [PITR mechanics](https://www.postgresql.org/docs/18/continuous-archiving.html), [Docker isolated gateway behavior](https://docs.docker.com/engine/network/port-publishing/), [Standard Webhooks signing](https://raw.githubusercontent.com/standard-webhooks/standard-webhooks/main/spec/standard-webhooks.md), [pg_textsearch interface](https://raw.githubusercontent.com/timescale/pg_textsearch/main/README.md), [pgvector dimension limits](https://raw.githubusercontent.com/pgvector/pgvector/master/README.md), [SDK retry defaults](https://raw.githubusercontent.com/anthropics/anthropic-sdk-python/main/src/anthropic/_constants.py) and [illustrated model prices](https://platform.claude.com/docs/en/about-claude/pricing). Those building blocks do not establish the unimplemented end-to-end guarantees.