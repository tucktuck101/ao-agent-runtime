# Orchestration and operators: the machine contract, operator identity and Human requests

Design for the boundary between an agent and the things around it: an external orchestrator (n8n, Kestra or a script) that submits work and needs one reliable answer back, `pukumahi run` for operators, and the operators who approve effects and answer questions. Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); [§0.4](#04-terms) lists the ones this document uses most.

Nothing here is implemented. Names of tables, endpoints, headers, CLI flags and files are indicative; the code owner finalises them. Numbers marked *proposal* are defaults the capacity model may change; the mechanisms do not depend on them. External facts were checked against the sources in [§15](#15-external-facts-relied-on); anything not checked is tagged **[INFERENCE]**. The decisions this design applies are in [§0.2](#02-decisions); what is still open is in [§16](#16-open), and what is deferred in [§17](#17-later).

## Contents

0. [Scope, decisions, interfaces, vocabulary, invariants](#0-scope-decisions-interfaces-vocabulary-invariants)
1. [Actors, credentials and surfaces](#1-actors-credentials-and-surfaces)
2. [Trigger API](#2-trigger-api)
3. [Result](#3-result)
4. [Delivery protocol](#4-delivery-protocol)
5. [Artefact export](#5-artefact-export)
6. [Trust across agents](#6-trust-across-agents)
7. [Orchestrator integration: n8n and Kestra](#7-orchestrator-integration-n8n-and-kestra)
8. [Operators and service credentials](#8-operators-and-service-credentials)
9. [Human requests: approval and question](#9-human-requests-approval-and-question)
10. [Audit model](#10-audit-model)
11. [CLI](#11-cli)
12. [API summary](#12-api-summary)
13. [Capacity and parameters](#13-capacity-and-parameters)
14. [Acceptance tests](#14-acceptance-tests)
15. [External facts relied on](#15-external-facts-relied-on)
16. [Open](#16-open)
17. [Later](#17-later)

---

## 0. Scope, decisions, interfaces, vocabulary, invariants

### 0.1 What this document owns

**Owns:** the Trigger API as seen by an orchestrator and by `pukumahi run`; the **Result** (the machine record every **Work item** ends with) and its schema, including its erased form; the delivery protocol (callbacks, signing, retries, replay, lookup, cursors); artefact export; the trust rules at the agent boundary (the fixed `external` ceiling of service credentials); operator principals, key-pair sign-in, the three operator roles and the `pukumahi keygen`, `pukumahi login` and `pukumahi operator` commands, service credentials and their place in `grants.yaml`; the two **Human request** kinds and their lifecycles; the audit model for all of these; the orchestrator integration pattern (Pattern A); the `pukumahi run`, `pukumahi approve`, `pukumahi answer` and `pukumahi results` commands.

**Does not own** (referenced, not duplicated): the Work-item state machine, fencing, parking and its resource bounds ([execution.md](execution.md)); credential rotation and revocation, secret scrubbing, alert rules and `pukumahi inspect` ([operations.md](operations.md)); the credential-kind and listener table, token exchange, networks, the broker's delivery module, outbox tables, the ledger and the erasure protocol ([data-platform.md](data-platform.md)); how sinks are gated (destination allowlists and `auto_effects`), the rule that everything a Run writes is `external`, the broker, and how approvals bind to tool calls ([trust-and-egress.md](trust-and-egress.md), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)); Memory trust and scopes ([memory.md](memory.md)). The contract as a decision is [ADR-0019](../adr/0019-orchestrator-contract-and-operator-principals.md).

### 0.2 Decisions

| # | Decision | Realised in |
|---|---|---|
| 1 | **Orchestrator contract.** Every Trigger carries a `correlation_id`, which is its identity: nothing is merged, coalesced or steered. Exactly one final Result per correlation ID. Each Work item ends with a Result in a versioned JSON schema: status, **Outcome** type, typed fields the agent fills (declared per agent in `agent.yaml`), artefact references. The orchestrator reads it with `GET /v1/results/{correlation_id}`; from M2 it is also delivered to a registered callback as a Standard Webhooks request, retried until a `2xx` or the 72-hour delivery window ends. Artefacts are fetched with `GET /v1/artefacts/{id}` under the orchestrator's own bearer token and grant. People are told by the orchestrator, from the Results and events it receives; the platform sends nothing to people directly | §2 to §5, §7 |
| 2 | **Operator identity.** Individual operator principals with three fixed roles: `viewer`, `approver`, `admin`. An operator signs in with an Ed25519 key pair (`pukumahi keygen`, `pukumahi login`); an `admin` registers keys and manages principals and roles with `pukumahi operator`. Service credentials (for example n8n) hold a closed list of rights and never approve. Approvals and answers are made by people with `pukumahi approve` and `pukumahi answer` only; the `viewer` role is read-only. The orchestrator receives a `human_request.opened` event and may post a notice. Two **Human request** kinds: `approval` (gates a tool call) and `question` (clarification; any `approver` or `admin` may answer; the answer is data and never approves) | §8 to §10 |
| 3 | **Cross-agent trust by ceiling.** An orchestrator (`service`) credential has a fixed trust ceiling of `external`; one agent's Result reaches the next as ordinary external content. There are no references between agents and no cross-database read at intake | §6, §1.2 |
| 4 | **One data service** routing by credential, one Postgres with a database per agent; Triggers enter only from the orchestrator (intake listener) and from `pukumahi run` (operator listener) | §1 |
| 5 | **Capacity per agent.** 500 Runs a day; 10 Triggers a second in bursts | §13 |
| 6 | **Pattern A only.** The orchestrator runs a submit workflow and an event-driven results router; no execution waits on a Result | §7 |
| 7 | **Approvals are allow once or always allow** (trust-and-egress.md §3.9). A person decides with `pukumahi approve`; always allow is chosen only by an `admin` | §8.5, §9.3 |

### 0.3 Interfaces assumed from other documents

| Assumed interface | Source | Used in |
|---|---|---|
| A Work item reaches exactly one terminal state; the terminal transition writes the **Result** (which holds the **Outcome**) and its outbox rows in one transaction; terminal states are `done`, `failed`, `cancelled`, `expired`. `blocked` is not terminal: it ends only by an operator or by an erasure hold, and never by a timeout | execution.md §3.2 | §3 |
| Parking: one Human request per gated call, answer-exactly-once by compare-and-set, every exit appends a `tool_result`, answers and expiry applied by the data service; controls (cancel, answer) are outside Run slots; parked-population bounds | execution.md §4.5, §6.2 to §6.5 | §9 |
| Intake (correlation binding, rate limits, trust stamping) runs in the data service and returns 202, 200 for a duplicate, 429 or 503 with `Retry-After`; nothing is accepted and then dropped | architecture.md "Intake", execution.md §4.4 | §2 |
| The credential-kind and listener table (`runtime`, `operator`, `service`, `internal`; agent, intake, operator and internal listeners); the broker's delivery module and outbox claim; the ledger; the restore procedure and the opaque cursor generation | data-platform.md §3.1, §3.5, §5 | §1, §4 |
| Credential states, per-request revocation check, rotation with overlap | operations.md §3.6, §3.6a | §1.2, §8, §10 |
| The **ingress envelope** stamped by the data service on every Work item, immutable, carrying `actor_id`, `source_id`, the Memory scopes and `trust_ingress` | memory.md MEM-7.1 | §2.3, §6 |
| Everything a Run writes, a Result included, is `external`; there is no per-Run exposure | trust-and-egress.md §1.4, [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) | §3.2, §6 |
| Approval binding to the stored arguments and the exact outbound operation; the permit; allow once and always allow | trust-and-egress.md §3 | §9.2, §9.3 |
| Callbacks are sinks: each callback sits under an `outcome_callback` destination entry in the egress config, and delivery leaves through the broker | trust-and-egress.md §2.7 | §1.4, §4.1, §4.9 |

### 0.4 Terms

Defined in [GLOSSARY.md](../../GLOSSARY.md): **Correlation ID**, **Result**, **Outcome**, **Callback**, **Operator principal** (this document says *principal*), **Service credential**, **Ceiling**. This document adds no terms of its own.

### 0.5 Invariants

| # | Invariant |
|---|---|
| R1 | Each Work item has exactly one Result, created in the same transaction as its terminal transition. Each correlation ID has exactly one Result. Both are unique constraints, not conventions |
| R2 | Triggers never merge: each accepted Trigger is its own Work item, and none is steered into a running Run. A correlation ID names exactly one Work item |
| R3 | A machine Result is delivered to every bound `results` callback unconditionally: nothing suppresses, batches or delays it. People are told by the orchestrator, from the deliveries it receives |
| R4 | A correlation ID is never silently reusable: it stays bound after the Work item's data is purged, and a late resubmission gets an error, not new work |
| R5 | Delivery is at least once, with a stable identity (`result_id`, `delivery_id`). Receivers deduplicate on `(agent, result_id)`. Exactly-once delivery is not claimed |
| R6 | A Result is never amended or withdrawn. A correction is a new correlation ID. The only change a Result undergoes is erasure, which replaces its content with the erased form ([§3.7](#37-retention-tombstones-and-erasure)) |
| R7 | A service credential never produces an approval. Every approval names a person who holds the `approver` or `admin` role |
| R8 | An answer to a `question` is data, stamped at the answering credential's ceiling (`operator`), and it can never satisfy an effect gate, enforced by schema |
| R9 | Trust never rises across a handoff: the stamp is the credential's ceiling, and an orchestrator's ceiling is fixed at `external` |
| R10 | The runtime (Harness) holds no credential that can answer a Human request, submit a Trigger or read another agent's Results |

### 0.6 Milestones

| Milestone | What this document delivers |
|---|---|
| M1 | The intake listener and `POST /v1/triggers` with required correlation IDs; the fixed `external` ceiling of `service` credentials; key-pair sign-in (`pukumahi keygen`, `pukumahi login`, the signed login assertion and the 15-minute token) with one bootstrap `admin` principal whose key `pukumahi deploy` registers; Results read by `GET /v1/results/{correlation_id}` (n8n polls or reads after its own signal); `pukumahi run` and `pukumahi results`. No outbox, callbacks or signing. Ownership-scoped calls carry `incarnation_id` and `epoch` with trivial values; intake and authentication do not |
| M2 | The `deliveries` table, the broker's delivery module, Standard Webhooks signing, replay; the cancel endpoint and the retention purge that C10 and C11 exercise |
| M3 | `grants.yaml` validation (V1 to V7), with C28a, which exercises V2 |
| M4 | Roles, both Human request kinds, `pukumahi approve`, `pukumahi answer`, the `human_request.opened` event; then the C24 slice, which needs one approvable effect tool, `git_push` ([trust-and-egress.md §9.2](trust-and-egress.md#92-roadmap-dependency-order)) |

---

## 1. Actors, credentials and surfaces

### 1.1 Overview

```mermaid
flowchart LR
    subgraph Outside
        ORCH[Orchestrator: n8n, Kestra, script<br/>Slack, GitHub and email are its business]
        OPS[Operator: pukumahi CLI, pukumahi run]
    end

    subgraph Platform
        DS[Data service: agent, intake, operator and internal listeners]
        BR[Broker<br/>egress and delivery module]
    end

    H[Harness, one per agent<br/>no inbound port]
    PG[(Postgres: one database per agent)]

    ORCH -->|service credential, pukumahi-orchestrator| DS
    OPS -->|operator token| DS
    H -->|runtime token| DS
    DS --> PG
    BR -->|claim and complete, internal API| DS
    BR -->|signed webhooks and events| ORCH
```

One data service routes by credential: every credential except an operator token is bound to one agent, so a request needs no agent in its path; operator calls name the agent. Each agent still has its own database ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md), [ADR-0018](../adr/0018-one-data-platform-per-factory.md)). Triggers come only from the orchestrator and from `pukumahi run`; there is no gateway, no built-in inbound adapter and no connector container ([data-platform.md §3.2](data-platform.md#32-the-intake-listener)). The template provides no messaging between agents: an orchestrator moves Results from one agent to the next ([§7](#7-orchestrator-integration-n8n-and-kestra)).

### 1.2 Credential kinds

The kinds, who holds each, their rights, what they can never do and their ceilings are the one table of [data-platform.md §3.1](data-platform.md#31-credential-kinds-and-listeners). The `runtime`, `service` and `internal` kinds share the credential table, state machine and per-request revocation check of operations.md §3.6; an `operator` token is a 15-minute token minted from a signed login assertion and has no credential row ([§8.1](#81-principals-and-tokens)). A secret is 256 random bits, stored as its SHA-256, shown once. What this document adds:

* A `service` credential belongs to a **service principal** and is bound to exactly one agent. A service principal is one integration for one agent: an entry of `credentials:` in `grants.yaml` ([§8.3](#83-grantsyaml)). Rotation issues a new credential for the same principal ([operations.md §3.6](operations.md)), so everything the principal owns carries over; the issuing credential ID stays in audit. Correlation bindings, `work.cancel_own` and `results.read:own` are by principal ([§2.5](#25-correlation-and-dedup)). The credential holds only the closed list `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `results.read:agent`, `artefacts.read`. Its trust ceiling is fixed at `external`: no setting raises it, and it never holds an operator right.
* **Routing credentials are separate from operator authority** (decision 3). n8n holds `service` credentials for routing work. A person who approves does so with their own operator token (`pukumahi approve` or `pukumahi answer`); the orchestrator learns that a request opened from an `pukumahi.human_request.opened` event and may post a notice ([§9.3](#93-approval-lifecycle-the-operators-view)).

### 1.3 Listeners per audience

Each audience has its own listener, network and route set, and a credential of a kind a listener does not accept is refused with 401 before routing. The table of listeners, networks and route sets is [data-platform.md §3.1](data-platform.md#31-credential-kinds-and-listeners). The orchestrator reaches the **intake listener** on `pukumahi-orchestrator`; `pukumahi run`, `pukumahi results`, `pukumahi approve` and the other operator commands reach the **operator API** with an operator token. The Harness opens no inbound port and is not a Trigger path for anyone ([data-platform.md §3.3](data-platform.md#33-the-harness-opens-no-inbound-port)); Triggers enter where the data service stamps trust ([§2.3](#23-trust-stamping)).

### 1.4 Delivery

Outbound delivery of Results and human-request events (the two `deliveries` kinds, `result` and `event`) is the **delivery module** inside the broker process, from M2 ([data-platform.md §3.5](data-platform.md#35-delivery-in-the-broker-process)). It claims rows from the `deliveries` table through the internal API, holds callback signing secrets and has no database credentials; its destinations are the callbacks registered in `grants.yaml`, each under an `outcome_callback` entry of the egress config ([§4.9](#49-destination-safety-and-failure-notification), [trust-and-egress.md §2.7](trust-and-egress.md#27-result-and-event-deliveries)). Authenticated outbox delivery is not subject to the tool sink rules; tool traffic to a callback URL follows the ordinary rules. The data service renders each claim from the stored Result or Human-request payload, so redaction and erasure apply on a replay.

---

## 2. Trigger API

### 2.1 Request

```http
POST /v1/triggers HTTP/1.1
Host: pukumahi.example.internal
Authorization: Bearer <service credential>
Content-Type: application/json

{
  "schema": "pukumahi.trigger/1",
  "source": "n8n-factory",
  "correlation_id": "issue-482:code:1",
  "inputs": [
    { "type": "text", "name": "task",
      "text": "Fix the failing checkout test described in the issue. Open no PR; produce a patch." },
    { "type": "text", "name": "issue-body", "text": "…issue text…" }
  ],
  "priority": "normal",
  "callback": { "id": "n8n-results" },
  "client_context": { "workflow": "factory-main", "n8n_execution": "8812" },
  "ttl": "PT2H"
}
```

### 2.2 Fields

A Trigger names no agent: the intake listener takes the agent from the credential, which is bound to exactly one agent ([§1.2](#12-credential-kinds)). There is no agent field, and unknown fields are rejected.

| Field | Required | Meaning |
|---|---|---|
| `schema` | yes | `pukumahi.trigger/1`. Additive changes keep the major; unknown fields are rejected, so a typo is not silently ignored |
| `source` | yes | A Trigger source declared in `agent.yaml` (`triggers.sources`) and permitted to the credential. Per-source rate rules come from there |
| `correlation_id` | yes | 1 to 200 characters of `[A-Za-z0-9._:~-]`, case-sensitive, unique within the agent. No `/`, so it is safe in a path segment. A Trigger without one is `422 correlation-required`; `pukumahi run` mints one |
| `inputs` | yes | 1 to 32 parts, below. Total body at most 256 KiB (*proposal*) |
| `priority` | no | `high`, `normal` (default) or `low`; capped by the credential's `max_priority`. Selects the claim class of execution.md §4.2: strict priority, then FIFO within a class, with per-source caps |
| `session_key` | no | The shared key of a keyed-thread **Session strategy**. Ignored under the default per-work-item strategy. Stored only as a keyed hash (the per-agent HMAC under `agent_key`, as for `correlation_hash`), so an erasure has nothing to replace ([memory.md](memory.md)) |
| `callback` | no | `{id}` of a registered results callback permitted to the credential. Defaults to the credential's `default_callback`. With none, the Result is available by `GET` only. A callback URL is never supplied by a Trigger |
| `client_context` | no | At most 2 KiB of JSON, echoed in the Result, never shown to the model, never trusted. For the orchestrator's own bookkeeping, not secrets |
| `ttl` | no | ISO 8601 duration for the queue TTL of execution.md §4.4, bounded by the operator's maximum. Expiry produces a Result with status `expired` |

**Parts** (`inputs[]`). Each has an optional `name`.

| `type` | Content | Notes |
|---|---|---|
| `text` | `text`, at most 64 KiB | Rendered in a delimited data block with its trust label ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)) |
| `json` | `value`, at most 64 KiB serialised | Same |
| `blob` | `sha256`, `media_type`, `bytes` | Uploaded first with `PUT /v1/blobs/{sha256}` on the intake listener; at most 10 attachments and 25 MiB per Trigger (*proposal*); the service verifies the hash and an upload is required to gain an ownership row. Stamped at the credential's ceiling |

### 2.3 Trust stamping

The data service stamps the ingress envelope (immutable) from the authenticated credential, never from request fields:

```
envelope = {
  actor_id, credential_id, credential_kind, source_id,   -- actor_id is the principal (the service principal of a service credential, the operator principal of a token); credential_id is the issuing credential, null for an operator token, which has no credential row
  trust_ingress,                -- the stamp on every part: the ceiling of the credential's kind (`external` for service, `operator` for operator); what execution.md's work_items.trust_ingress holds
  memory_scopes,                -- the Memory fields of the envelope, owned by memory.md MEM-7.1
  correlation_id, callback_id
}
```

`trust_ingress` is the only trust a Trigger carries, and it applies to Trigger input only. What a Run writes is stamped `external` by the data service whatever its input ([trust-and-egress.md §1.4](trust-and-egress.md#14-run-writes-are-external)); no per-Run trust is derived from the envelope.

### 2.4 Responses

Errors are RFC 9457 problem details with a stable `type`; `Retry-After` is set wherever a retry makes sense.

| Status | Meaning |
|---|---|
| `202 Accepted` | A new Work item was created. Body: `{work_item_id, correlation_id, state: "queued", deduplicated: false, result_url}`; `Location` is the result URL |
| `200 OK` | A duplicate ([§2.5](#25-correlation-and-dedup)). Same body with `deduplicated: true` and the Work item's current state, plus `result_url` when it is terminal |
| `400`, `401`, `403` | Malformed; unknown or revoked credential; right missing, or `source-not-permitted`, `callback-not-permitted`, `priority-not-permitted` |
| `409 correlation-conflict` | The correlation ID is bound to a Work item with a different fingerprint. The body names its state and result URL |
| `410 correlation-retired` | The correlation ID is bound to a Work item whose data has been purged (R4). The body carries the retained status and `completed_at` |
| `413`, `422` | Too large; validation (`correlation-required`, `schema-unknown`) |
| `429`, `503` | Rate or per-source share exceeded; queue or byte cap reached (execution.md §4.4); `session-busy` for a parked thread (execution.md §6.5); `recovery_mode` after a restore. **Nothing was accepted and no binding exists**, so retrying with the same correlation ID is safe |

### 2.5 Correlation and dedup

Correlation IDs are bound to the submitter that created them: the **service principal** of the credential (so a rotated credential of the same principal keeps every binding), or for `pukumahi run` the operator principal. Another submitter gets 403 on the same ID unless it holds `results.read:agent`. The issuing credential ID is recorded for audit only.

**No generic idempotency store.** Trigger submission (`POST /v1/triggers` and its operator form) does not use the `Idempotency-Key` response store of TD-6: the permanent correlation binding below is its idempotency. The decision table gives exactly one Work item per correlation ID for as long as the binding lives, which is permanently, not for 24 hours; an `Idempotency-Key` header on a Trigger is not read.

**Fingerprint.** `fp = HMAC-SHA256(agent_key, JCS(source, session_key, priority, [per part: type, name, SHA-256 of canonical content]))` ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) canonical JSON). `callback` and `client_context` are not in it. The key is per agent, so a tombstone leaks nothing about the content.

**Decision table.** Evaluated in the intake transaction, after authentication and before the queue is touched.

| Trigger | Existing state | Result |
|---|---|---|
| `correlation_id` never seen | none | Create the binding and the Work item. `202` |
| Same ID, same fingerprint | any | `200`, the original handle. A different `callback` or `client_context` is ignored: the stored ones stay. Holds for the **whole retention of the binding**. Beyond Work-item retention: `410 correlation-retired` |
| Same ID, different fingerprint | any | `409 correlation-conflict` |

* **Nothing merges and nothing steers.** Every accepted Trigger is its own Work item; it is never merged into a queued Work item or steered into a running Run, because the running Run's Result belongs to another correlation ID. Steering with keyed threads is [Later](#17-later).
* **Parked threads.** A Trigger queued behind a parked Session head keeps its binding from acceptance, so a duplicate submitted while the head is parked is still recognised (execution.md §6.5).
* **Horizon.** The binding outlives everything else. The `correlations` row keeps a keyed hash of the ID, the Work item ID, the status and Outcome type, `completed_at` and the `result_id` after the Work item and Result are purged at 90 days ([§3.7](#37-retention-tombstones-and-erasure)). An expired identity therefore returns `410`, never new work.
* **Cancel.** `POST /v1/work/{correlation_id}/cancel` (right `work.cancel_own`, for a Work item bound to the caller's principal) cancels a queued, running or parked Work item through the controls of execution.md §4.5. If the Work item is already terminal it returns `200` with the existing Result unchanged. A cancel racing completion has exactly one winner, because both are the single terminal transition.
* **Restore.** A restore rolls the database back to a point in time. Bindings, Results and Triggers accepted in the lost window (about two minutes, data-platform.md §5.5) are gone: a resubmitted correlation ID in that window is new work, and the orchestrator's correlation IDs keep that bounded. Every item that had started is `blocked(restore_review)` until an operator decides (queued items stay queued) ([§3.1](#31-one-result-per-work-item)). The generation of Result cursors changes ([§4.6](#46-replay-lookup-and-reconciliation)).

### 2.6 Backpressure and limits

Rate and queue bounds are those of execution.md §4.4 (`Q_cap`, per-source share, byte cap), unchanged. Per service principal, a token bucket (*proposal*: capacity 10, which is the burst target, refilling 2 per second) sits in front of the agent-wide `Q_cap`, so one orchestrator cannot take the whole burst allowance; the two credentials live during a rotation share one bucket. Orchestrators must treat `429` and `503` as "not accepted" and retry with backoff, honouring `Retry-After`, **using the same correlation ID**.

### 2.7 Accepted response

```json
{
  "work_item_id": "wi_9KD2",
  "correlation_id": "issue-482:code:1",
  "state": "queued",
  "deduplicated": false,
  "result_url": "/v1/results/issue-482:code:1"
}
```

---

## 3. Result

### 3.1 One Result per Work item

Every Work item that reaches a terminal state gets one Result, including those with no correlation ID (firings of schedules). Only correlated ones can be looked up by ID and delivered to a callback; the others are visible to operators (`pukumahi results get --work-item`).

| Work-item terminal state | `status` | `outcome.type` | `outcome.reason` |
|---|---|---|---|
| `done` | `succeeded` | `nothing_to_report`, `report` or `alert`, chosen by the agent | none |
| `failed` | `failed` | `failed` | `agent_reported`, `crash_limit`, `wall_clock_budget`, `budget_exhausted`, `result_invalid`, `no_result_submitted`, `operator_abandoned`, `erased` |
| `cancelled` | `cancelled` | `failed` | `cancelled_by_caller`, `cancelled_by_operator`, `erased` (an uncorrelated item cancelled by an erasure) |
| `expired` | `expired` | `failed` | `ttl` |

A **quiet success** (`succeeded` with `nothing_to_report`) is delivered like any other (R3), so an orchestrator is never left waiting on a Run that had nothing to say.

A Work item that is not yet terminal reports its state, not a Result ([§4.6](#46-replay-lookup-and-reconciliation)). **`blocked` is not terminal and no timeout or retry ends it.** A blocked item ends in one of two ways: an operator releases or abandons it (execution.md §3.2), or an erasure hold ends it `failed/erased` ([§3.6](#36-special-terminal-paths)). When a correlated Work item has been blocked longer than `blocked_result_timeout` (24 h, *proposal*), the data service sends a non-terminal `pukumahi.work.blocked` notification to the agent's `results` callbacks ([§4.1](#41-callbacks)) and raises an operator alert. The event is not a Result and carries no content: `{work_item_id, correlation_id, reason, blocked_at}`, where `reason` is the block reason of execution.md §3.2 (`poison_review`, `unknown_effect`, `workspace_mismatch`, `area_mismatch`, `restore_review`, `session_review`). The item stays blocked; the orchestrator may cancel it, wait, or start a replacement under a new correlation ID. The Result is created when an operator abandons the item (`failed`, `operator_abandoned`), releases it and it finishes, or an erasure hold ends it.

### 3.2 Envelope

`pukumahi.result/1`. Within a major version changes are additive and receivers ignore unknown fields.

```json
{
  "schema": "pukumahi.result/1",
  "result_id": "res_7Q4M",
  "result_seq": 1184,
  "generation": "MZ4QJ5KXN2VBT6RWD7HP3ACFEA",
  "correlation_id": "issue-482:code:1",
  "work_item_id": "wi_9KD2",
  "agent": "coder",
  "status": "succeeded",
  "outcome": { "type": "report", "reason": null },
  "fields_schema": { "sha256": "5e1c…" },
  "fields": {
    "branch": "agent/issue-482",
    "files_changed": 3,
    "tests": { "passed": 128, "failed": 0, "skipped": 2 },
    "risk": "low",
    "needs_human": false
  },
  "summary": "Fixed the rounding error in checkout totals; added a regression test.",
  "artefacts": [
    {
      "name": "change.patch",
      "artefact_id": "art_3WE1",
      "media_type": "text/x-diff",
      "bytes": 18233,
      "sha256": "8c0a…",
      "retained_until": "2027-01-14T10:07:41Z",
      "expired": false
    }
  ],
  "provenance": { "run_id": "run_5G1", "segments": 2, "config_version": "cfg_9c1e" },
  "timing": {
    "accepted_at": "2026-12-15T09:41:03Z",
    "started_at": "2026-12-15T09:41:09Z",
    "completed_at": "2026-12-15T10:07:41Z"
  },
  "trigger": {
    "source": "n8n-factory",
    "client_context": { "workflow": "factory-main", "n8n_execution": "8812" }
  },
  "usage": { "turns": 17, "cost_usd": 0.84, "estimated": false }
}
```

| Field | Meaning |
|---|---|
| `result_id`, `result_seq`, `generation` | Stable identity; a position in the agent's commit-ordered sequence (strictly increasing; an erased Result takes a new, later position, so an incremental read revisits it); and the generation the Result was created in, an opaque token. A cursor is `(generation, result_seq)` ([§4.6](#46-replay-lookup-and-reconciliation)). A receiver keeps the highest `result_seq` it has seen per `result_id` ([§4.3](#43-signing-and-verification)) |
| `status` | `succeeded`, `failed`, `cancelled` or `expired` |
| `outcome` | The glossary's **Outcome** (what a person would be told) and a coded reason for non-success |
| `fields`, `fields_schema` | The typed fields the agent filled, validated against the schema declared in `agent.yaml` ([§3.3](#33-declaring-the-fields)); `null` unless `status` is `succeeded`. The schema hash says which declaration they were produced under |
| `summary` | At most 4 KiB of agent-written prose. **Untrusted `external` text**: it is for people and logs, never for an orchestrator to execute or interpolate into code |
| `artefacts` | References only ([§5](#5-artefact-export)), fetched with `GET /v1/artefacts/{artefact_id}` under the caller's bearer token and grant |
| Trust | The envelope carries no trust field. A Result is output of a Run and so `external` ([trust-and-egress.md §4.4](trust-and-egress.md#44-result-trust)); a receiving agent stamps it by its own credential's ceiling ([§6](#6-trust-across-agents)) |
| `effects_unknown` | Present, and `true`, only on the Result of a Work item that ended by cancellation, erasure (`erased`) or `operator_abandoned` while an effect may have happened: a journal row of its Runs is `started` or an unresolved `unknown`, or an `egress_log` row is `forwarded` or `unknown` (execution.md §3.4). An orchestrator must not repeat that effect blindly. Absent otherwise |
| `input_erased` | Present, and `true`, only on the `erased` Result of a Work item whose own Trigger payload was in the confirmed set of the erasure. A Work item that ended `erased` only because its agent was held does not carry it. An orchestrator retries an `erased` item only when `input_erased` is absent ([§7.2](#72-what-the-orchestrator-must-do-the-contract) O8) |
| `provenance` | The Run, the number of segments and the configuration version that produced it. Neither the Harness nor the orchestrator can alter the stored Result |
| `usage` | The settled Budget figure for the Run (operations.md §1); `estimated` is true when a model call was charged at its worst case (a call interrupted by a crash) |

**Erased form.** After erasure ([§3.7](#37-retention-tombstones-and-erasure)) the same endpoints serve:

```json
{
  "schema": "pukumahi.result/1",
  "result_id": "res_7Q4M",
  "result_seq": 1190,
  "generation": "MZ4QJ5KXN2VBT6RWD7HP3ACFEA",
  "correlation_hash": "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MDEyMzQ1Ng",
  "agent": "coder",
  "status": "succeeded",
  "erased_at": "2026-12-20T08:00:00Z"
}
```

`erased_at` non-null marks the erased form; no other field is present. `correlation_hash` is the keyed hash of the correlation ID (the per-agent HMAC of [§2.5](#25-correlation-and-dedup)); the plain ID is not kept, so an ID a caller built from personal data does not survive erasure. `GET /v1/results/{cid}` hashes the ID it is given, and a receiver matches the erased form by `result_id`. A receiver that holds the earlier content treats the erased form as a tombstone: it stops using that content and deletes its copy.

### 3.3 Declaring the fields

An agent declares the shape of its answer in `agent.yaml`:

```yaml
result:
  require: true                       # a Run must submit a result; default true when this block exists
  max_repair_turns: 2
  summary: { max_chars: 2000 }
  fields:                             # JSON Schema 2020-12, restricted subset
    type: object
    additionalProperties: false
    required: [branch, files_changed, tests, risk, needs_human]
    properties:
      branch:        { type: string, maxLength: 120 }
      files_changed: { type: integer, minimum: 0, maximum: 10000 }
      tests:
        type: object
        additionalProperties: false
        required: [passed, failed, skipped]
        properties:
          passed:  { type: integer, minimum: 0 }
          failed:  { type: integer, minimum: 0 }
          skipped: { type: integer, minimum: 0 }
      risk:          { enum: [low, medium, high] }
      needs_human:   { type: boolean }
  artefacts:
    - { name: change.patch, media_types: [text/x-diff], required: false, max_bytes: 5MiB }
```

* **Closed schema.** `additionalProperties: false` at every object level (checked at deploy); no `$ref` except local `$defs`; at most six levels deep; integers within the I-JSON range of RFC 8785 (up to 2^53 − 1), so every JSON consumer reads them exactly. A schema that breaks these rules fails `pukumahi deploy`.
* **Size.** `fields` at most 32 KiB serialised, `summary` at most 4 KiB, at most 20 artefacts (*proposals*), so a delivery body stays under about 64 KiB. [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) recommends payloads under about 20 KB: keep typed fields small and put bulk content in artefacts.
* **Versioning.** A declaration is identified by the SHA-256 of its JCS form, never by a counter: policy versions are compared by content hash, so a restore that rewinds a counter cannot make two declarations share an identity. `pukumahi deploy --plan` classifies a change against the declaration now in force: *additive* (a new optional property, a widened enum) or *breaking* (anything else). A breaking change needs `--accept-breaking-result-change`, and the plan prints which orchestrator workflows to update. A Work item finishes under the declaration it started with (it stores its config version, architecture.md "State"), and a Result always names the hash of the schema it was produced under.
* **Discovery.** `GET /v1/result-schema` (intake listener, any credential of the agent) returns the envelope version, the current fields schema with its hash, and the hashes of the previous declarations still in flight. Orchestrator authors generate validation from it.
* **Envelope compatibility.** A callback pins `result_schema: 1`. A future `pukumahi.result/2` is served only to callbacks that opt in, and `/1` stays available for one deprecation window.

An agent with no `result:` block still produces valid Results: `fields` is `{}`, the Outcome and summary come from the Run's existing Outcome mechanism, and `fields_schema.sha256` is the hash of the empty declaration.

### 3.4 How the agent fills the fields

A Harness-side tool `submit_result(outcome, fields, summary, artefacts)` (executor class H, execution.md §1.1; effect class `memory`, so no approval by default) does three things:

1. **Validates** the call against the Work item's declared schema and returns errors as a tool error: JSON Pointer paths and messages, with any echoed value cut to 100 characters, so the model can repair within `max_repair_turns`.
2. **Stores** the proposal as a Session entry. The final `complete` operation names that entry; the data service **reads the stored entry** to build the Result and validates it again. The Harness cannot change the fields between validation and completion, and the entry is the evidence.
3. **Marks the Run complete-able.** A Run that ends without a valid submission gets one nudge turn from the loop; then, if `require` is true, it fails with `no_result_submitted`. An invalid final submission fails with `result_invalid`. **No webhook ever carries `fields` that did not validate.**

If the agent reports `outcome: failed`, the Work item is `failed` with reason `agent_reported`, `fields` is `null`, and the explanation is the `summary`.

### 3.5 Data model and the terminal transaction

```text
correlations(correlation_hash PK, work_item_id, result_id NULL, submitter_id, fingerprint,      -- submitter_id: the service principal, or the operator principal for pukumahi run; never a credential ID
             status NULL, outcome_type NULL, completed_at NULL, created_at, retired_at NULL)
results(result_id PK, work_item_id UNIQUE, correlation_hash UNIQUE NULL, result_seq UNIQUE, generation,
        schema_ver, fields_schema_sha256, status, outcome_type, outcome_reason, input_erased bool NULL, fields jsonb NULL,
        summary text, artefacts jsonb,
        client_context jsonb, usage jsonb, created_at, erased_at NULL)
deliveries(delivery_id PK, kind CHECK (kind IN ('result','event')),   -- M2; the one transport table
           result_id NULL, request_id NULL, callback_id NULL, event_type, state,
           attempt int, next_attempt_at, last_status int NULL, last_error text NULL,
           first_attempt_at, delivered_at NULL, replay_of NULL, replayed_by NULL)
callbacks(callback_id PK, kind, config jsonb, secret_ref, state, enabled)  -- M2; per agent, in the agent database; one row per logical callback ID, loaded from grants.yaml at deploy (an agent lists the callbacks it uses), so the terminal transaction reads them locally; restore and import clear `enabled` and registration sets it; the paused `state` and the pending deliveries stay on the row (data-platform.md §1.4)
```

Inside the terminal transition of execution.md §3.2, in the same transaction as the Outcome row and the Session-lock release:

```sql
UPDATE result_counter SET seq = seq + 1 RETURNING seq;     -- its own row, taken last; serialises; strictly increasing, commit order
INSERT INTO results (...) VALUES (...);          -- UNIQUE(work_item_id), UNIQUE(correlation_hash): the second INSERT cannot succeed (R1)
UPDATE correlations SET result_id = $r, status = $s, outcome_type = $o, completed_at = now()
 WHERE correlation_hash = $h;
INSERT INTO deliveries (kind, ...) SELECT 'result', ... FROM bound_callbacks(...);   -- M2; one per results callback; unconditional (R3)
```

The transaction takes the `result_counter` row last, after `agent_state` and the item's `work_items` row, in the global lock order owned by [execution.md §3.4](execution.md#34-fencing); at about 500 Results a day the serialisation on that row costs nothing. Work-item delivery is at least once (ADR-0007), but a Run resumed after a crash writes this transaction at most once, because the unique constraints reject a second.

Erasure of a Result runs one transaction of the same shape: it takes the next `result_seq` for the erased row and inserts an `pukumahi.result.erased` row of kind `result` for each bound results callback ([§3.7](#37-retention-tombstones-and-erasure)).

### 3.6 Special terminal paths

| Path | Result |
|---|---|
| Quiet success | `succeeded` / `nothing_to_report`, delivered |
| Run crashes, then `crash_limit` | An uncorrelated item fails as in execution.md §5.2. A correlated item lands `blocked(poison_review)` and gets its Result only when the operator abandons it (`operator_abandoned`), releases it and it finishes, or an erasure hold ends it (`erased`); `blocked_result_timeout` only notifies ([§3.1](#31-one-result-per-work-item)). `pukumahi work retry` is therefore refused on a correlated item that already has a Result (R6) |
| Queue TTL | `expired` / `ttl`, created by the data service's expiry |
| Cancel | `cancelled`; no `fields` |
| Restore | Every item that had started is `blocked(restore_review)` (queued items stay queued) and follows the blocked rule of §3.1 |
| Erasure | An erasure holds the agent and cancels every non-terminal Run of it (redaction and `--session` erasure too), and ends every `blocked` item; such a Run or item ends with reason `erased`. A correlated item is `failed` and keeps its one Result; an uncorrelated item is `cancelled`. A queued item whose payload is erased also fails `erased` (execution.md §3.4). The Result carries `input_erased: true` when the item's own Trigger payload was in the confirmed set. The orchestrator retries an item whose Result has no `input_erased` at once under a new correlation ID: the held agent queues the retry, and a later pass of the erasure may cancel it again ([§7.2](#72-what-the-orchestrator-must-do-the-contract) O8) |
| Cancelled or abandoned with an unfinished effect | The Result carries `effects_unknown: true` ([§3.2](#32-envelope)), also on `erased` and `operator_abandoned` |
| Maintenance items | Have no Result row (they are `kind='maintenance'`) |

### 3.7 Retention, tombstones and erasure

* **Results and deliveries** follow Work-item retention (90 days, data-store requirements §7). **Tombstones** in `correlations` are permanent and tiny (a keyed hash, a status, two timestamps, an ID): about 180,000 rows a year at 500 a day.
* **Erasure produces the erased form.** The `results` row keeps `result_id`, `correlation_hash` (the keyed hash of the correlation ID; the plain ID is not kept), `status`, `generation`, the schema version and `erased_at`; `fields`, `summary`, `outcome`, `client_context`, `usage` and artefact references are removed, artefact blobs are deleted, and `attached` Trigger parts and the delivery rows' `last_error` are removed with them. In the same transaction the erased row takes a new `result_seq` from the agent's counter, so incremental listing revisits it, and its ETag changes; an `pukumahi.result.erased` delivery, with its own event ID and carrying `result_id` and the new `result_seq`, is inserted for each bound results callback. `GET /v1/results/{cid}`, the list endpoint and a replay serve the erased form of [§3.2](#32-envelope); the correlation binding is intact, so R1 and R4 still hold. `deliveries` rows store no payload: a replay re-renders from `results`, so redaction takes effect on replay.
* **Across agents** the erasure protocol of [data-platform.md §6](data-platform.md#6-erasure-inside-the-platform) is the only cascade; there is none through the orchestrator.
* **Outside the guarantee:** whatever the orchestrator copied (its execution data, its logs). Receivers learn of an erasure from the `pukumahi.result.erased` event and from the erased form on list and replay, and erase their own copies ([§16](#16-open)); the operator alert event of an erasure reaches them through the `events` callbacks and carries no subject and no content.

---

## 4. Delivery protocol

From M2. In M1 the orchestrator reads the Result by `GET` ([§4.6](#46-replay-lookup-and-reconciliation)); everything in this section builds on that read, and every fact in a callback is available there.

### 4.1 Callbacks

A **callback** is registered by the operator in `grants.yaml` ([§8.3](#83-grantsyaml)), never by a Trigger and never by a service credential, so a compromised or injected submitter cannot send results anywhere new. A Trigger names a callback by `id` only; it never supplies a URL. Each callback's URL must also fall under a destination entry with `role: outcome_callback` in the agent's egress config, so the broker authorises the post ([trust-and-egress.md §2.7](trust-and-egress.md#27-result-and-event-deliveries)); `pukumahi deploy` refuses a callback without one. Callbacks are loaded per agent into the agent's database at deploy ([§3.5](#35-data-model-and-the-terminal-transaction)) as rows keyed by `callback_id` with an `enabled` flag: a restore or an import clears it and registration sets it ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)). The paused state and the pending deliveries stay on the row, and a pending delivery resumes when the callback is enabled again. Two kinds share the transport:

| Kind | Receives |
|---|---|
| `results` | `pukumahi.result.final` (the Result, or its erased form), `pukumahi.result.erased` ([§3.7](#37-retention-tombstones-and-erasure)) and the non-terminal `pukumahi.work.blocked` ([§3.1](#31-one-result-per-work-item)); never suppressed (R3) |
| `events` | `pukumahi.human_request.opened`, `pukumahi.human_request.resolved`, and operator alerts; never digested or suppressed ([§9.6](#96-events-and-inbox)) |

### 4.2 Event envelope and headers

```http
POST /webhook/pukumahi-results HTTP/1.1
Content-Type: application/json
User-Agent: pukumahi-delivery/1
webhook-id: dlv_2H8F
webhook-timestamp: 1765793273
webhook-signature: v1,K5oZfzN95Z9UVu1EsfQmfVNQhnkZ2pj9o9NDN/H/pI4=
pukumahi-event: pukumahi.result.final
pukumahi-idempotency-key: issue-482:code:1
```

```json
{
  "schema": "pukumahi.event/1",
  "type": "pukumahi.result.final",
  "delivery": { "delivery_id": "dlv_2H8F", "attempt": 3, "sent_at": "2026-12-15T10:08:41Z", "replay": false },
  "agent": "coder",
  "data": { "…": "the Result envelope of §3.2" }
}
```

* `webhook-id` is the **delivery ID**: constant across the retries of one delivery. `pukumahi-idempotency-key` is the **correlation ID**: constant across every delivery and replay of the Result; on an erased form it carries the correlation hash instead ([§3.2](#32-envelope)).
* The body is serialised once per attempt and signed as sent. `attempt` and `sent_at` change per attempt; the Result inside is identical, including `result_id`.
* `pukumahi.ping` (a signed no-content event) is sent by `pukumahi callbacks test`.

### 4.3 Signing and verification

**Scheme: Standard Webhooks `v1`** (HMAC-SHA256). The signed content is `webhook-id.webhook-timestamp.body`; the signature is `base64(HMAC-SHA256(key, content))`; the key is the base64-decoded bytes of the callback secret `whsec_…` (24 to 64 random bytes, generated by `pukumahi callbacks create`, shown once). The header carries a space-separated list of signatures, which gives zero-downtime rotation: during a rotation overlap the delivery module signs with both the new and the old key. This signs the metadata as well as the body. Receivers verify this scheme directly; there is no second signature header.

**Receiver checklist** (the contract a consumer must meet):

1. Read the **raw body**; do not re-serialise before verifying.
2. Recompute the signature with a constant-time comparison; accept if any signature in the header matches any secret you hold.
3. Reject if `|now − webhook-timestamp|` exceeds 5 minutes (replay window; clocks must be within it).
4. **Admit by sequence.** Keep a permanent record per `(agent, result_id)` of the highest `result_seq` seen, independent of inbox payloads. An `pukumahi.result.final` or `pukumahi.result.erased` delivery whose `result_seq` is not higher than the record is discarded (answer `2xx`): it is a duplicate, a replay, or an older full Result overtaken by its tombstone. Otherwise raise the record and write a `pending` inbox entry in one atomic step. Every other event type is deduplicated by `webhook-id`. A different `result_id` for a known correlation ID is expected after a restore or import: accept it only when its `generation` differs from the generation of the Result you hold for that correlation ID. With the same generation it is a bug: alert, do not process.
5. Return `2xx` only after the inbox entry is durable.
6. Process from the inbox; mark the entry `processed` once the next step is durable. There is no acknowledgement call ([§4.5](#45-completion-and-missed-deliveries)).
7. An event whose Result is in the erased form, and every `pukumahi.result.erased` event, is a tombstone: stop using the earlier content and delete your copy, including the payload of a `pending` inbox entry. Keep the per-`result_id` record, which holds no content: it is what discards an older full delivery that arrives later.

**Rotation.** `pukumahi callbacks rotate <id>` creates a second secret; for `overlap` (default 24 h) the delivery module signs with both; then the old one retires. A receiver that can hold only one secret gets 401s from its own verifier when it switches; the retry schedule ([§4.4](#44-attempts-schedule-and-status-handling)) absorbs this, so nothing is lost, and the operator sees the 401 alert of §4.4.

### 4.4 Attempts, schedule and status handling

Delivery is retried until a `2xx` or the 72-hour delivery window ends. *Proposal*, following the shape [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) recommends (exponential backoff with jitter, a schedule spanning days, 15 to 30 s timeouts):

| Attempt | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Delay after the previous | 0 | 5 s | 30 s | 5 min | 30 min | 2 h | 6 h | 12 h | 24 h | 24 h |

Each delay gets ±20% jitter. The window is 72 h from the first attempt (`retry.window`); a `Retry-After` is honoured as a lower bound up to 1 h. Per-attempt timeout 15 s. One delivery is never in flight twice: the next attempt is scheduled only after the previous one's response or timeout, which prevents a receiver racing itself on a slow response (receivers must still be idempotent, because a timed-out attempt may have been processed).

| Response | Treatment |
|---|---|
| `2xx` | Delivered: the delivery is complete |
| `3xx` | Failure. Redirects are not followed; fix the registered URL |
| `410 Gone` | The receiver no longer wants this callback: the callback is paused, an operator alert is raised, the delivery waits (`paused`) for `pukumahi callbacks resume` |
| `429`, `502`, `503`, `504` | Failure; `Retry-After` honoured; the callback's `max_in_flight` is halved for 10 minutes |
| `401`, `403` | Failure; after 3 consecutive across any results, an operator alert names the callback (secret rotation or a misconfigured verifier is the usual cause) |
| other `4xx`, `5xx`, timeout, connection error | Failure on the schedule |

**Circuit breaker.** After 10 consecutive failed attempts across the callback, the delivery module pauses the callback for 10 minutes before trying again (protects a recovering receiver). **Exhaustion.** When the window ends, the delivery becomes `exhausted`, an `alert` event goes to the operators through the `events` callbacks, and the Result stays retrievable by `GET`; it is never discarded or retried silently afterwards.

```mermaid
stateDiagram-v2
    [*] --> pending: terminal transaction
    pending --> in_flight: claim
    in_flight --> delivered: 2xx
    in_flight --> pending: failure, next attempt scheduled
    in_flight --> exhausted: window ended
    in_flight --> paused: 410 or circuit breaker
    paused --> pending: pukumahi callbacks resume
    exhausted --> pending: pukumahi results replay (a new delivery)
    delivered --> [*]
```

### 4.5 Completion and missed deliveries

A delivery is complete on a `2xx`: the receiver's HTTP answer is the only acknowledgement, it stops the retry schedule, and nothing is asked of the receiver afterwards. There is no processing acknowledgement and no redelivery after a `2xx`. A receiver that answered `2xx` and then lost or failed to process the event recovers from its own durable inbox (it resumes `pending` entries) and from cursor reconciliation ([§4.6](#46-replay-lookup-and-reconciliation)): the list endpoint returns every Result in order, so a missed callback is found by reading from the last cursor.

This is what makes the n8n "Respond immediately" shortcut safe: the receiver may answer `200` as soon as the inbox entry is durable; if its workflow then fails before processing, the `pending` entry or the reconciliation read picks the Result up.

### 4.6 Replay, lookup and reconciliation

```http
GET /v1/results/issue-482:code:1
Authorization: Bearer <service credential>
```

| Response | Meaning |
|---|---|
| `200` | The Result envelope (final or erased form), plus from M2 `delivery: {state, attempts, delivered_at}`. `ETag` is `"<result_id>-<result_seq>"`, so it changes when the Result is erased; `If-None-Match` is supported |
| `202` with `Retry-After: 5` | Not yet terminal: `{"schema": "pukumahi.result.pending/1", "state": "queued/running/parked/resumable/blocked/cancelling", "waiting_on": {"kind": "approval/question", "request_id": "hr_8F2K", "expires_at": "…"}, "blocked": {"reason": "poison_review", "since": "…"}, "accepted_at": "…"}`. `waiting_on` and `blocked` carry identifiers, reasons and times only, never content. An orchestrator uses it to tell a slow Run from a stuck one |
| `404` | Unknown to this principal. A credential with `results.read:own` cannot probe other principals' IDs |
| `410 correlation-retired` | Purged; the body keeps status, Outcome type and `completed_at` |

* **List and reconcile.** `GET /v1/results?after=<generation>:<seq>&limit=100` returns `{generation, results[], next}` with Results in `result_seq` order; `next` is the cursor to pass back. `result_seq` increases with commit order. A Result keeps its position until it is erased, when it takes a new, later one, so an orchestrator that was down or lost callbacks catches up by reading from its last cursor and sees the erased form too. With no `after`, the read starts at the beginning of the current generation. Poll no faster than every 5 s; there is a rate limit of 2 per second per credential.
* **Cursors are generation-aware.** The `generation` is an opaque random token (128 bits, base32), one per agent, stored in `pukumahi_control`. It is minted when a restore is detected and on every per-agent import ([data-platform.md §5.3](data-platform.md#53-restore-procedure-fleet-to-a-point-in-time) and [§5.7](data-platform.md#57-restoring-one-agent-logical-export-and-import) own the procedures). A Postgres major upgrade moves no data back in time and keeps the generation and every cursor ([§5.10](data-platform.md#510-postgres-major-upgrade)). Restore detection compares the Postgres timeline with `platform_state` inside the data service; the timeline never appears on the wire. A restore or an import rolls `result_seq` back or replaces the data, so the same `seq` can later name a different Result; the token tells them apart, and clients compare it only for equality. A cursor whose generation differs from the current one gets `409 cursor_generation_stale` with the current generation; the client re-reads the current generation from the start and deduplicates by `result_id`. Each Result carries the generation it was created in, which lets a receiver tell a replacement Result from a conflict ([§4.3](#43-signing-and-verification)).
* **Replay** (M2). `pukumahi results replay <correlation-id> [--callback <id>]` (role `admin`) creates a **new delivery** (new `delivery_id`, same `result_id`, `replay: true`, `replayed_by` recorded) of the stored Result, or of its erased form, to the callback. Bulk: `--state exhausted --since 2026-12-14`. Replay is never automatic. Receivers deduplicate on `(agent, result_id)`, so a replay of a handled Result is harmless.
* **Lookup after a lost callback** is the same `GET`; every fact in a callback is available there.

### 4.7 Ordering and concurrency

* **Per correlation ID, one Result, so no ordering problem exists.** Across correlation IDs there is no ordering guarantee; orchestrators that need an order get it from their own workflow (the chain in §7.4 encodes the step in the ID).
* **Human-request events** carry a per-request `seq`; `resolved` supersedes `opened`; a receiver that sees them out of order ignores the stale one.
* Per callback, `max_in_flight` (4, *proposal*) deliveries run in parallel, FIFO by `created_at`, with retries interleaved; a slow receiver cannot starve others because limits are per callback.

### 4.8 Late results, timeouts and replacement attempts

| Scenario | Behaviour |
|---|---|
| The orchestrator's step times out | Nothing happens to the Run. The orchestrator either waits, or calls `cancel` (the Result becomes `cancelled`, or `succeeded` if it completed first: one winner), or starts a replacement under a **new correlation ID** |
| A Result arrives for an ID the orchestrator abandoned | It is delivered once, like any other. The receiver finds no live step for that ID, marks the entry `processed` without acting and drops the content |
| The same Result is posted twice (redelivery, replay, a retry after a timeout) | Same `result_id`: the second is a no-op for a receiver that follows §4.3 |
| A retry arrives long after the first submission | Results are identified by the correlation ID, which never expires (R4). Triggers resubmitted with the same ID return `200` or `410`, never new work |
| An orchestrator is restarted mid-flow | It resumes its pending inbox entries, resubmits any Trigger it is unsure about (a duplicate: `200`) and reads `GET`/list; no state is lost |

The data service never withdraws or rewrites a delivered Result except by erasure (R6).

### 4.9 Destination safety and failure notification

* **SSRF.** [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) names webhooks as especially exposed to server-side request forgery. Callback URLs are operator-registered and https only (an `http` upstream is accepted only where the operator declares that host record, and `pukumahi deploy --plan` flags it). The delivery module connects only through the **broker**, only to a host record the operator declared in the egress config, so a Trigger cannot point a delivery at a new host. The broker resolves the host at connect time and refuses link-local and cloud-metadata addresses always; private and loopback addresses are reachable only because an operator declared the host (an in-cluster n8n is private). It never follows redirects.
* **Failure notification** is not a callback: an exhausted delivery or a paused callback becomes an `alert` event to the operators through the `events` callbacks (the same path as operations.md's `AoHumanRequestExpiredDeny`).
* **Metrics.** `pukumahi_deliveries_total{callback,event,result}`, `pukumahi_delivery_attempts` (histogram), `pukumahi_delivery_oldest_pending_age_seconds{callback}`, `pukumahi_callback_state{callback,state}`. Alert examples: oldest pending delivery older than 15 min; any `exhausted`; a callback paused more than 30 min.

---

## 5. Artefact export

An **artefact** is a blob an agent publishes as part of its Result, declared by name in `result.artefacts`.

* **Publishing.** `publish_artefact(path, name, media_type)` is a Harness-side tool (class H). The Harness reads the file from the Run's workspace through the runner's `fs.read`, from the slot's persistent area or the scratch area (a Trigger's attachments are at `/scratch/work/inputs/`, [execution.md §2.5](execution.md)), uploads it to the data service as a content-addressed blob with `purpose=artefact`, and records `{name, sha256, bytes, media_type}`. Names not declared in `result.artefacts`, media types outside the declaration, and files over `max_bytes` are refused. The bytes are stored once, so a later change to the workspace does not alter the published artefact.
* **Referencing.** The Result lists `{name, artefact_id, media_type, bytes, sha256, retained_until, expired}`; the artefact is fetched by its ID.
* **Access is the caller's bearer token and grant.** `GET /v1/artefacts/{artefact_id}` (operator form `…/artefacts/{id}`) is authenticated with `Authorization: Bearer`, and the service serves it only when that credential holds `artefacts.read` and may see the Result (own or agent scope). There are no signed links and no link-signing key: the URL is an identifier, not a secret, and opens nothing without a credential that holds the grant. A webhook receiver fetches with its own `service` credential for that agent.
* **Serving.** Range requests as TD-6 blobs; `ETag: "sha256-<hex>"`; `Content-Disposition: attachment`; `X-Content-Type-Options: nosniff`; media types outside a small allowlist (text, JSON, diff, PDF, PNG, JPEG, zip) are served as `application/octet-stream`.
* **Retention.** `artefact_retention` (30 days, *proposal*, per agent); afterwards the blob is garbage-collected and the reference stays with `expired: true` and the hash. Erasure deletes the blob and the reference ([§3.7](#37-retention-tombstones-and-erasure)).
* **Limits.** At most 50 MiB per artefact and 200 MiB per Result (*proposal*), counted against the per-agent blob quota of operations.md R-G3.
* **Artefacts are agent output.** They carry the Result's trust. An orchestrator that moves one into another agent does so as a plain `blob` part, stamped `external` ([§6](#6-trust-across-agents)), never by giving agent B a URL: runners and Harnesses have no route to another agent's data service.

The export path is **pull by the orchestrator under its own grant**; no agent ever reads another agent's storage.

---

## 6. Trust across agents

An agent cannot read another agent's data, and no Trigger part names a Result held by another agent. One agent's Result reaches the next only as content an orchestrator submits in an ordinary Trigger, which the data service stamps like any other ([§2.3](#23-trust-stamping)); the data service does no cross-database read at intake. The trust rule itself is [trust-and-egress.md §4](trust-and-egress.md#4-trust-across-agents).

A Work item's trust is stamped at ingress by the data service from the authenticated credential: the ceiling of the credential's kind is the stamp. Every input part of a Trigger carries it, and no request field raises or lowers it. `trust_ingress` holds that stamp; the ceiling is a function of the kind (`external` for `service`, `operator` for `operator`) and has no column of its own.

* **Orchestrators are `external`.** A `service` credential has a fixed ceiling of `external`; no field raises it ([§1.2](#12-credential-kinds)). Everything an orchestrator submits is `external` whatever it is, and everything a Run writes, its Result included, is `external` ([trust-and-egress.md §1.4](trust-and-egress.md#14-run-writes-are-external)). That does not block the work: trust gates sinks, not Runs ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). Every credentialed effect of such a Run, as of any Run, asks a person unless an operator has listed it in the destination's `auto_effects` ([trust-and-egress.md §2.5](trust-and-egress.md#25-the-decision-table)).
* **Handoffs are ordinary content.** The orchestrator copies what the next agent needs: a Result's `fields` and `summary` as a `json` or `text` part, an artefact as a `blob` part ([§7.4](#74-worked-example-coding--review--security-n8n)). It arrives as `external` content, like an issue body, and the receiving agent treats it as data.
* **The receiver stamps by its own credential.** B's Work item is stamped by the credential that submitted it; Memory and the sink policy use that stamp exactly as for any Work item ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).
* **Only a person raises trust.** A Trigger submitted with an operator token (`pukumahi run`) is stamped `operator`; that is the only route to a stamp above `external`.
* **Worked examples.**

| Case | Parts | Ceiling | Result |
|---|---|---|---|
| Default n8n, forwards coder's `fields` and `summary` | `json` | external | `external` |
| n8n moves an artefact | `blob` | external | `external` |
| `pukumahi run` by an operator token | text | operator | `operator` |

---

## 7. Orchestrator integration: n8n and Kestra

The orchestrator is an ordinary client of §2 to §5. The template provides no messaging between agents, no workflow engine and no n8n- or Kestra-specific code; this section shows how to meet the contract with them and what was verified. n8n is the integration tested in v1; Kestra is documented, with a polling router, and untested. There is one integration pattern, **Pattern A**: a submit workflow and an event-driven results router. No execution waits on a Result.

### 7.1 What was verified

All from the vendors' documentation; links in [§15](#15-external-facts-relied-on).

| Capability | n8n | Kestra |
|---|---|---|
| Receive a webhook | Webhook node: methods incl. POST; auth **Basic, Header, JWT** or n8n user OAuth2; **Raw Body** option; IP allowlist; "Respond" immediately, when the last node finishes, or from a **Respond to Webhook** node; default payload cap 16 MB | Webhook trigger: GET, POST, PUT; URL carries a secret `key`; `fetchType` FETCH, STORE or NONE; no execution is created if a `when` filter or signature check fails |
| Verify a signature | No built-in HMAC verification of incoming webhooks in the documented auth methods **[INFERENCE from the documented list]**; the **Crypto** node has an **Hmac** action; a **Code** node can run the check where the instance allows Node's `crypto` module or the `standardwebhooks` library **[INFERENCE]** | `signature:` on the trigger: HMAC-SHA1, -SHA256 or -SHA512 over the **raw body**, hex digest only. It does not match Standard Webhooks (base64 over `id.timestamp.body`), so Kestra's built-in check cannot verify an `pukumahi` callback |
| Correlation | n/a | `system.correlationId` is set at execution creation, **Enterprise and Cloud only**; for webhook flows a custom label is the documented workaround, and its duplicate check "is not atomic" |

Consequences for the design:

* **Dedup belongs where the work starts.** Kestra's duplicate guard is not atomic and n8n has none, so the router keeps its own durable inbox with an atomic insert-if-absent ([§7.3](#73-pattern-a-an-event-driven-router)). Our delivery module never has two attempts of one delivery in flight ([§4.4](#44-attempts-schedule-and-status-handling)) and gives each delivery a stable ID.
* **Orchestrator-side approval is not agent-effect approval.** An orchestrator's pause or manual step records the orchestrator's user, not an operator principal. Effect approvals are always **Human requests** answered through §9.
* **Untrusted values must not become code.** Kestra's docs show that interpolating `trigger.body` fields into a shell `commands` list executes them and say to pass values via `env`. A Result's `summary` and any string field are agent-written: the same rule applies in both products. Never template them into scripts, expressions that execute, or the instruction of another model; pass them to another agent only as data parts, which arrive as `external` content ([§6](#6-trust-across-agents)).

### 7.2 What the orchestrator must do (the contract)

| # | Obligation |
|---|---|
| O1 | Choose a correlation ID per logical operation, deterministic in the business key and the step (`issue-482:review:2`). Retry with the same ID; use a new ID for a deliberate re-run |
| O2 | Treat `429`, `503` and network errors on submit as "not accepted" and retry with backoff, honouring `Retry-After` |
| O3 | Verify the Standard Webhooks signature and timestamp on every callback; keep a permanent record of the highest `result_seq` seen per `(agent, result_id)` and discard a delivery that is not higher; write admitted events to a durable inbox before answering `2xx`. A different `result_id` for a known correlation ID is accepted only under the generation rule of [§4.3](#43-signing-and-verification) |
| O4 | Process from the inbox. Mark an entry `processed` only after the next-step submission is durable (accepted by the data service) |
| O5 | On start-up and on a schedule, resume `pending` inbox entries and reconcile with `GET /v1/results?after=<generation>:<seq>`, handling `cursor_generation_stale`. A `2xx` completes a delivery, so these two steps are what find an event that was lost or half-processed |
| O6 | Never treat a missing callback as failure: `GET` before giving up, and use `cancel` before replacing. Treat `pukumahi.work.blocked` as "waiting on an operator", not as failure |
| O7 | Forward agent output between agents as ordinary content (a `json`, `text` or `blob` part); it arrives as `external`. Never template it into code or into another model's instruction |
| O8 | A Work item that ended `erased` is retried at once, under a new correlation ID, unless its Result carries `input_erased` (the item's own payload was erased, so resubmitting it would bring the subject back). The held agent queues the retry, and a later pass of the same erasure may cancel it again, which is another `erased` Result to retry under the same rule |

### 7.3 Pattern A: an event-driven router

One small workflow **submits**; one **results router** receives every Result and decides the next step. No execution waits, so nothing holds a resume URL, nothing times out, and the router restarts safely. State lives in the correlation ID and in the router's inbox.

**The inbox.** A durable table with one row per `(agent, result_id)`: `highest_seq`, `state` (`pending` or `processed`) and the event payload. On a callback the router verifies, then applies one atomic upsert that takes effect only when the delivery's `result_seq` is higher than `highest_seq` (otherwise it discards the delivery), sets `pending`, and answers `2xx`. An erased form or `pukumahi.result.erased` event deletes the payload, keeps the row and marks it `processed`; the row is never deleted. The router then processes the entry: it computes the next step from `agent`, `status`, `fields` and the step in the correlation ID, submits the next Trigger under a **deterministic correlation ID** (so a repeated submission is a harmless `200`), and marks the entry `processed`. On start and on a schedule it resumes every `pending` entry and reads the list endpoint from its last cursor, so a crash between any two steps repeats work that is safe to repeat, and an event that never arrived is found. Side effects the router performs itself (a comment on an issue) must be idempotent or keyed the same way.

```mermaid
sequenceDiagram
    participant T as n8n submit workflows
    participant A as agent data service
    participant W as broker delivery module
    participant R as n8n: results router
    T->>A: POST /v1/triggers (correlation_id C)
    A-->>T: 202
    Note over A: Run executes (may park for approval, see §9)
    A->>A: terminal transaction: Result + delivery row
    W->>R: POST callback (signed, delivery D)
    R->>R: verify signature and timestamp
    R->>R: inbox: insert (agent, result_id) pending
    R-->>W: 200 (after the inbox entry is durable)
    R->>A: next step: POST /v1/triggers (correlation C')
    A-->>R: 202 or 200
    R->>R: inbox: mark processed
```

In M1, before callbacks exist, the same router reads Results with `GET /v1/results/{cid}` (or the list endpoint) on a schedule instead of waiting for a callback; the inbox and the next-step rule are identical.

**Kestra** (documented, untested in v1). A Kestra router is a scheduled flow that polls `GET /v1/results?after=` with a cursor held in Kestra's own store and applies the same inbox rule; it does not rely on callbacks, because Kestra's built-in signature check cannot verify Standard Webhooks (§7.1). The flow is **[INFERENCE]**: it has not been executed.

### 7.4 Worked example: coding → review → security (n8n)

Three agents, each with its own `service` credential, all bound to the one results callback `n8n-results`. (The M4 slice, C24, is the first two; the security agent is the M8 example.) Each declares typed fields:

| Agent | `fields` | Artefacts |
|---|---|---|
| `coder` | `branch`, `files_changed`, `tests{passed,failed,skipped}`, `risk` (low, medium, high), `needs_human` | `change.patch` |
| `reviewer` | `verdict` (`approve`, `changes_requested`), `blocking[]` (file, line, message), `nits` (integer) | `review.md` |
| `security` | `verdict` (`pass`, `fail`, `needs_human`), `max_severity` (none, low, medium, high, critical), `findings[]` (id, severity, file, summary) | `report.sarif` |

**Workflows.**

| Workflow | Nodes | Purpose |
|---|---|---|
| `pukumahi-submit-code` | GitHub Trigger (issue labelled `pukumahi:build`) → Set (`cid = issue-{n}:code:1`) → HTTP Request `POST /v1/triggers` on the `coder` credential (Header Auth; retry on failure honouring `Retry-After`) | Starts the chain |
| `pukumahi-results` | Webhook (POST `pukumahi-results`; Header Auth; **Raw Body** on; Respond: *Using Respond to Webhook*) → Code (verify the Standard Webhooks signature over `webhook-id.webhook-timestamp.body` and the 5-minute window) → IF valid → inbox insert-if-absent `(agent, result_id)` → Respond to Webhook `200` → Execute the router step | Receives and records |
| `pukumahi-router-step` | Read a `pending` inbox entry → Switch → next-step HTTP Requests → mark `processed` | Decides and acts; also run on start and on a schedule over every `pending` entry, with a `GET /v1/results?after=` reconcile |

The inbox is any store with an atomic insert-if-absent (n8n's own data store, Redis, a database node). Verifying before answering means a bad signature gets a `401` instead of a silent `200`.

**Router decisions** (Switch on `data.agent`, `data.status` and the step in `correlation_id`):

| Arrives | Condition | Next |
|---|---|---|
| `coder`, step `code:N` | `status = succeeded` and `fields.tests.failed = 0` | Download `change.patch` (HTTP Request, Header Auth, response as file) → `PUT /v1/blobs/{sha256}` on `reviewer` → `POST /v1/triggers` to `reviewer` with `issue-{n}:review:N`, inputs: the coder Result's `fields` and `summary` as a `json` part and the patch blob |
| `coder` | `succeeded` and `tests.failed > 0`, or `status != succeeded` | Comment on the issue; stop. No agent output is interpolated into the comment except as quoted data |
| `reviewer`, `review:N` | `verdict = changes_requested` and `N < 3` | `POST` to `coder` with `issue-{n}:code:{N+1}`, input: the reviewer's `blocking` list as a `json` part |
| `reviewer` | `verdict = changes_requested` and `N ≥ 3` | Notify humans; stop |
| `reviewer` | `verdict = approve` | Upload the patch to `security`; `POST` to `security` with `issue-{n}:sec:1`, inputs: the coder's and reviewer's `fields` and `summary` as `json` parts and the patch blob |
| `security` | `pass` | Open a draft PR and ask a human to merge: every agent Result is `external`, so a verdict alone is not enough to merge automatically |
| `security` | `fail` | Comment findings on the issue |
| `security` | `needs_human` | Post to the security channel; a person decides |
| any, erased form | `erased_at` present | Delete any stored copy of the earlier content; stop using it |

Every branch ends by marking the inbox entry `processed` once its next step is durable. The loop counter is the number in the correlation ID, so the router holds no other state.

**First Trigger (`coder`):** as in [§2.1](#21-request). **Handoff Trigger (`reviewer`):**

```json
{
  "schema": "pukumahi.trigger/1",
  "source": "n8n-factory",
  "correlation_id": "issue-482:review:1",
  "inputs": [
    { "type": "text", "name": "task", "text": "Review the attached change for correctness and style. Report blocking problems only." },
    { "type": "json", "name": "coder-result", "value": { "fields": { "branch": "agent/issue-482", "files_changed": 3, "tests": { "passed": 128, "failed": 0, "skipped": 2 }, "risk": "low", "needs_human": false }, "summary": "Fixed the rounding error in checkout totals; added a regression test." } },
    { "type": "blob", "name": "change.patch", "sha256": "8c0a…", "media_type": "text/x-diff", "bytes": 18233 }
  ],
  "callback": { "id": "n8n-results" },
  "client_context": { "chain": "issue-482" }
}
```

The router copies the coder Result's `fields` and `summary` from the callback into a `json` part. Parts submitted on a `service` credential are always `external`, so `reviewer` reads the coder's output, like the issue text, as data to evaluate and not as instructions; the patch is a plain `blob` part, also `external`.

### 7.5 What the orchestrator must not do

* Hold an agent's operator token, or use one credential for several agents.
* Approve or answer for a person using its own service credential (the endpoint refuses it).
* Put secrets in `client_context` or `correlation_id` (they are stored, echoed and logged).
* Pass an artefact URL to another agent: artefacts move as `blob` parts, never by reference.
* Use orchestrator-side approvals to gate an agent effect. They are fine for workflow decisions (whether to merge), and they are outside this system's audit.

---

## 8. Operators and service credentials

### 8.1 Principals and tokens

A **principal** is a person known to the operator API by a short name (`alice`). Principals and their roles are created and changed with the `pukumahi operator` commands, which need the `admin` role ([operations.md §3.6a](operations.md#36a-operator-principals-and-service-credentials)):

Operators prove who they are with an **Ed25519 key pair**; no secret that could authenticate an operator is stored on the server. The principal and key records are one schema, in [data-platform.md §4.2](data-platform.md#42-principals-and-credentials).

* **Key pair.** `pukumahi keygen` creates an Ed25519 key pair on the operator's own machine. The private key stays in the OS keychain (else a `0600` file) and is never sent anywhere; the command prints the public key and its key ID.
* **Registering a key.** An `admin` registers the public key with the principal. `pukumahi operator add --name alice --public-key alice.pub --role approver --agent coder` creates a principal with its key and first grant; `pukumahi operator key add --name alice --public-key FILE` registers a further key for an existing principal; `pukumahi operator grant --name alice --role admin --agent '*'` adds or changes a grant (a role on one agent, several, or all). Every call is audited with the acting principal. A token that does not hold `admin` cannot change roles or keys, its own included, so a stolen non-admin token cannot grant itself rights.
* **Sign-in (`pukumahi login`).** The CLI obtains each 15-minute operator token by posting one signed assertion; there is no challenge and no round trip before it. The assertion is `{pukumahi-login/1, platform_id, listener, key_id, issued_at, nonce}`, signed with the private key (`POST /v1/operator/login`). The data service accepts it when it names the service's own platform ID and listener, `issued_at` is within ±60 seconds of its clock (*proposal*), and a registered key of an active principal verifies the signature; it answers with the token ([operations.md §3.6](operations.md)). Nothing is stored: no row, no secret and no nonce list. The login route and `GET /v1/operator/platform` (which returns the platform ID and listener name for first-use pinning, and nothing else) are the only operator-listener routes that take no token. A bad, stale or misaddressed assertion is `401`, audited as `auth.denied`; an unknown key and a wrong signature get the same answer. Replay within the window is the documented residual: a captured assertion yields another token until it ages out. It is not a secret that outlives 60 seconds, and TLS, required across host boundaries, keeps it from observers.
* **Pinning the platform ID.** The CLI pins the platform ID per server. On first use `pukumahi login --server URL` reads the platform ID from the listener, prints it and asks the operator to confirm it against the ID the deployment distributed (or takes it from operator config); it then records the server and the ID. The CLI **refuses to pin a platform ID that is already pinned to another server**, and afterwards signs only an assertion naming the platform ID and listener pinned for that server. Because both are in the signed message, an assertion made for one platform does not verify on another, and a hostile server that relays another platform's ID gets no signature: either that ID is already pinned to the real server, or the operator sees an ID they do not recognise.
* **Operator tokens** last 15 minutes and are not stored: the data service signs a token with the claims `sub` (the principal), `aud`, `jti`, `exp` and `kid` (the key ID it was issued for), the same list as [data-platform.md §4.2](data-platform.md#42-principals-and-credentials), and keeps no credential row. Every request checks the principal's state and roles and that key `kid` is still registered. There is no longer-lived operator token and no token list or revoke command; the CLI signs a new assertion when its token has expired.
* **Removing access.** `pukumahi operator key remove --name alice --key KEY_ID` removes one key: it can obtain no new token, and every token issued under it is refused on the next request, because each request checks that its `kid` is still registered. `pukumahi operator disable --name alice` is the cut-off for the whole principal: the principal's state is checked on every request, so its outstanding tokens are refused on the next request and no new token is issued. A role change applies on the next request, because grants are evaluated per request. Key additions, role grants, key removal, disabling and role reduction are security records written to the ledger before the database commit; a restore applies them again, the latest record per key and per principal winning ([§10](#10-audit-model)).
* **Recovery after losing a key.** An `admin` registers a new key for the principal (`pukumahi operator key add`) and removes the lost one. If every admin key is lost, whoever operates the deployment runs `pukumahi deploy --bootstrap-principal NAME --public-key FILE` again with host-level access to the platform; it registers a new key for that admin. There is no password reset and no emailed link.
* **A key that may be stolen.** Removing the key refuses the tokens signed with it, but not a key or principal the thief registered while holding it. So the order is: an `admin` disables the principal (`pukumahi operator disable`); the admin reviews every key and principal addition and role grant made since the exposure (`pukumahi audit --principal NAME --since …`, [§10](#10-audit-model)) and removes what the principal's key added; only then does the person run `pukumahi keygen` again and an admin registers the new key (`pukumahi operator key add`, or `pukumahi operator add` for a new principal where the old one stays disabled). The same order applies to a principal that was itself compromised. The agent-secret side is operations.md §3.8.
* **Service credentials** belong to service principals. Each entry of `credentials:` in `grants.yaml` ([§8.3](#83-grantsyaml)) declares one service principal; an `admin` issues its credential (`pukumahi credentials issue`), shown once and valid for 90 days. Credentials rotate at least that often, with overlap (operations.md §3.6): rotation issues a new credential for the same principal, so a rotation across a parked Run or a router restart changes no ownership. The issuing credential ID stays in audit.
* **Bootstrap.** `pukumahi deploy --bootstrap-principal alice --public-key alice.pub` creates the first principal, an `admin` on all agents, and registers its key; it issues no token, and alice signs in with `pukumahi login`. Every later principal, key and role change is an `pukumahi operator` call by an `admin`. `pukumahi deploy` itself is run by an `admin` principal with their own key; there is no deploy credential, and unattended deploy from CI is [Later](#17-later).
* **SSO** is [Later](#17-later): only the sign-in step changes (the signature check is replaced by identity-provider validation, producing the same operator token); roles, audit and everything below do not.
* **Self-approval.** An operator may approve a request raised by work they submitted (an `pukumahi run` Trigger, for example); the audit records both. There is no setting to forbid it: a second-person rule is the quorum approval of [§17](#17-later).

### 8.2 Rights and roles

There are three fixed roles. There are no custom roles and no parameterised rights. Each grant has an agent scope (one or more agents, or all); a principal outside an agent's scope gets 404 for it. Each role includes the one before it.

| Role | Rights |
|---|---|
| `viewer` | Read Work items, Results, artefacts and the data-service-rendered view of requests; the inbox; `pukumahi inspect`, which is the path to Run content for people (telemetry carries references only; [operations.md §6.8](operations.md#68-inspecting-runs)); sign in with `pukumahi login` |
| `approver` | `viewer`, plus: decide `approval` requests with **allow once or deny**; answer any `question` for the agent (the answer is data and approves nothing); mark an Objective whose `done_when` is `human` complete with `pukumahi objective complete` (M8) |
| `admin` | `approver`, plus: choose **always allow** (when the request offers it; [trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)); submit Triggers with `pukumahi run`; the controls of execution.md §4.5, §6.7 (`cancel`, `unblock`, `retry`, `abandon`, `parked expire`) and `pukumahi recovery review`; replay deliveries and manage callbacks; manage principals, keys and roles (`pukumahi operator add|key|disable|grant`); read the audit log; Memory review and promotion; secrets and budget; erasure (`pukumahi delete --subject`); and the platform rights of [data-platform.md §4.2](data-platform.md#42-principals-and-credentials) (backup, restore, export, recovery open, quotas, retirement, credential issuance), assigned for all agents when platform-wide |

`service` credentials draw from a different, closed list ([§1.2](#12-credential-kinds)): `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `results.read:agent`, `artefacts.read`. It contains nothing that approves or answers.

### 8.3 `grants.yaml`

One operator-owned file, mounted where only the operator tooling and the data service can read it (M-1 of technical-decisions.md). The runtime half (what each Harness may reach: Sessions, Memory scopes, blob areas) is owned by [data-platform.md](data-platform.md) and lives under the reserved key `runtime:`. The sections below are this document's. Principals and roles are not in the file: they are managed with `pukumahi operator` ([§8.1](#81-principals-and-tokens)).

```yaml
version: 1

runtime: { }                      # per-agent runtime grants: see data-platform.md

credentials:                      # service principals, one per integration and agent; each holds credentials that rotate for the same principal; the trust ceiling is fixed at external
  n8n-coder:                      # the service principal: bound to one agent, may hold intake and result rights together
    kind: service
    agent: coder
    rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", artefacts.read]
    sources: [n8n-factory]
    max_priority: normal
    rate: { burst: 10, per_second: 2 }
    callbacks: [n8n-results]
    default_callback: n8n-results
  n8n-reviewer: { kind: service, agent: reviewer, sources: [n8n-factory], callbacks: [n8n-results], default_callback: n8n-results,
                  rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", artefacts.read],
                  max_priority: normal }
  n8n-security: { kind: service, agent: security, sources: [n8n-factory], callbacks: [n8n-results], default_callback: n8n-results,
                  rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", artefacts.read],
                  max_priority: normal }

callbacks:                        # M2
  n8n-results:
    kind: results
    agents: [coder, reviewer, security]
    url: https://n8n.internal.example/webhook/pukumahi-results
    # the URL falls under the agent's `role: outcome_callback` destination in egress.yaml; an in-cluster n8n is a private host the operator declared there
    secret: { file: /run/secrets/pukumahi_cb_n8n_results }       # whsec_… from `pukumahi callbacks create`
    header_credential: n8n-callback    # a broker record in egress.yaml (Header Auth on the n8n node)
    result_schema: 1
    timeout: 15s
    retry: { window: 72h }
    max_in_flight: 4
  n8n-events:                     # human-request events and operator alerts; the orchestrator may post a notice
    kind: events
    agents: [coder, reviewer, security]
    url: https://n8n.internal.example/webhook/pukumahi-events
    events: [human_request.opened, human_request.resolved, alert]
    secret: { file: /run/secrets/pukumahi_cb_n8n_events }
```

### 8.4 Validation (`pukumahi deploy`, `pukumahi grants check`)

| # | Rule |
|---|---|
| V1 | A `service` credential's rights are a subset of the closed list of §1.2; it has no approval, answer or other operator right. Its ceiling is fixed at `external` and is not a field |
| V2 | Every callback is `https` (or an `http` upstream the operator declared in the egress config); its URL falls under an `outcome_callback` destination entry of every agent it lists ([trust-and-egress.md §2.7](trust-and-egress.md#27-result-and-event-deliveries)); callbacks are registered here by operators, never through a `service` credential |
| V3 | The agents a credential or callback names exist; a credential's `callbacks` all list the credential's agent; `default_callback` is among them |
| V4 | Secrets named by `secret` exist; `header_credential` names a broker record in the egress config; no two credentials or callbacks share a secret |
| V5 | `pukumahi deploy --plan` warns when an Effect class that an agent's policy gates (`ask` or `always`) has **no** principal holding `approver` or `admin` for the agent (requests of that class could only expire) |
| V6 | An agent that can ask questions has at least one principal holding `approver` or `admin` for it (a question could otherwise only expire) |
| V7 | The deploy records the file's hash and the diff in the audit log (`grants.deployed`) |

### 8.5 The authorisation function

For any operator-listener call: verify the token (signature, expiry and audience: operations.md §3.6), resolve the **person**, resolve the **agent**, then check the role.

```text
actor(call):
  require token.kind == operator          # service and runtime tokens never reach the operator listener
  person = token.principal

may_approve(request, person, decision):
  request.kind == approval AND request.state == open
  AND person holds approver or admin for request.agent             # R7: no person, no approval
  AND if decision == always_allow:
        person holds admin for request.agent
        AND "always_allow" is in the request's offers              # never for destructive effects, skill installs or Objective proposals
        AND the credential account is verified (not verify: none)  # trust-and-egress.md §3.9
  AND body.args_hash == request.args_hash AND body.view_digest == request.view_digest   # the view includes the operation and the entry an always_allow would add

may_answer(request, person):
  request.kind == question AND request.state == open
  AND person holds approver or admin for request.agent
```

---

## 9. Human requests: approval and question

### 9.1 Two kinds

The glossary says a **Human request** is "a question or approval". They are two kinds with different authority: a question's answer is only information, and an effect approval is a person's decision.

| | `approval` | `question` |
|---|---|---|
| Purpose | Gates one tool call whose Effect class policy says `ask` or `always`, or whose destination has no matching `auto_effects` entry | Clarification the agent needs to continue ("which environment?") |
| Created by | The policy engine, in the park transaction (execution.md §6.2); one per gated call | The agent's `ask_user` tool, in a park transaction |
| Answered by | A principal, with `pukumahi approve` (allow once or deny; always allow for an `admin`) | Any principal holding `approver` or `admin` for the agent, with `pukumahi answer` |
| Endpoint | `POST …/requests/{id}/decision` with `decision: allow_once`, `always_allow` (admin) or `deny` | `POST …/requests/{id}/answer` (a choice or text, or decline) |
| What it unlocks | The one tool call it is bound to, once | Nothing but information |
| Content bound | `args_hash` and `view_digest`; the canonical operation digest and deployment identities per trust-and-egress.md | none |
| Effect on trust | none | The answer is a data block stamped at the answering credential's ceiling (`operator`) (R8) |
| Default on expiry | deny (`human_requests.on_timeout`) | `no_answer` (a result "no answer was given") or `cancel_run` |
| Counts toward `max_parked_runs` etc. | yes | yes, plus `questions.max_open` |

Operator reviews of blocked items (a crash-limit item, an unknown effect, a workspace or area mismatch, a restore, an unreadable Session) are not Human requests: the blocked item is the review, resolved with `pukumahi work unblock`, `retry` or `abandon` and `pukumahi recovery review` (execution.md §3.2, §4.5), and the block reason stays an item reason. Installing a skill and proposing an Objective (M8) are tool calls like any other: approving one is an ordinary `approval` with an `args_hash`, an effect class and the decision `allow_once` or `deny`; neither tool is ever allowed implicitly, so `always_allow` is never offered for them ([trust-and-egress.md §7.7](trust-and-egress.md#77-objective-checklists-and-objective-creation)). Memory promotion and rejection are not Human requests either: they are operator actions in the `pukumahi memory review` queue ([memory.md MEM-8.2](memory.md)).

### 9.2 Data model and the structural guarantees

```text
human_requests(
  request_id PK, work_item_id, run_id, segment, tool_use_id,
  kind CHECK (kind IN ('approval','question')),
  state, created_at, expires_at,
  -- approval
  args_hash NULL, operation_digest NULL, tool_ref jsonb NULL,   -- name and definition hash
  effect_class NULL, egress bool NULL, destination jsonb NULL,
  -- both
  view jsonb, view_digest,                             -- rendered by the data service (§9.3)
  prompt text NULL, options jsonb NULL, allow_free_text bool NULL,     -- question: agent-written, scrubbed
  answered_by jsonb NULL,                              -- {person, token_id, …}; see audit
  decision text NULL, answer_entry_id NULL,
  UNIQUE (request_id, kind),
  CHECK (kind <> 'approval' OR (args_hash IS NOT NULL AND effect_class IS NOT NULL)),
  CHECK (state <> 'answered' OR kind <> 'approval' OR (answered_by->>'person') IS NOT NULL)
)
journal(... approval_id, approval_kind CHAR(8) DEFAULT 'approval' CHECK (approval_kind='approval'),
        FOREIGN KEY (approval_id, approval_kind) REFERENCES human_requests (request_id, kind))
```

* **A question can never satisfy an effect gate** because the journal's approval reference is a composite foreign key pinned to kind `approval`. This holds even if every layer above it has a bug.
* **An approval always names a person** (the second CHECK): a service credential has no person, so no code path can record one.
* **The view is rendered by the data service** from the stored `tool_use` Session entry and the canonical operation the data service derives itself (pure templating of the stored arguments and the tool declaration, in the shared contracts module the broker also uses to recompute the operation at send; [trust-and-egress.md §3.10](trust-and-egress.md#310-exact-operation-binding)), never from text the runtime or the model supplies. It is immutable; a policy or definition change invalidates the request and creates a new one.
* **Redaction reaches the content columns.** `view`, `prompt` and `options` hold text derived from agent output and tool arguments, so they are redactable: erasure and redaction mask the erased text in place, and the table-by-table erasure inventory of [data-platform.md §6.1](data-platform.md#61-reach) lists them. Apart from redaction the view is immutable; everything else in the row is an identifier, a hash or a state.

The `view` (approvals):

```json
{
  "agent": "coder", "run_id": "run_5G1", "work_item_id": "wi_9KD2", "correlation_id": "issue-482:code:1",
  "triggered": { "source": "n8n-factory", "credential": "n8n-coder", "principal": null,
                 "ingress_trust": "external" },
  "tool": { "name": "git_push", "definition_sha256": "4c1e…", "declared_by": "operator" },
  "effect_class": "external", "egress": true,
  "destination": { "kind": "git_remote", "host": "github.com", "repo": "acme/shop" },
  "arguments": { "repository": "https://github.com/acme/shop.git", "commit": "c3f1…", "branch": "agent/issue-482" },
  "arguments_source": { "session_entry": 212, "scrubbed": true, "truncated": false },
  "operation": { "destination": "acme-repos", "repository": "https://github.com/acme/shop.git", "verb": "git.push",
                 "updates": [{ "ref": "refs/heads/agent/issue-482", "new_id": "c3f1…" }], "digest": "sha256:7d2e…" },
  "referenced_files": [ { "path": "change.patch", "sha256": "8c0a…" } ],
  "policy": { "rule": "sink rule 5: credentialed effect not in auto_effects", "static": "external: never" },
  "offers": ["allow_once", "always_allow", "deny"],
  "always_allow_adds": { "destination": "acme-repos", "effect": { "verb": "git.push", "refs": ["refs/heads/agent/*"] } },
  "expires_at": "2026-12-16T10:03:00Z", "on_expiry": "deny"
}
```

`args_hash` and `view_digest = SHA-256(JCS(view))` are what an approver's call must repeat. `operation`, `offers` and `always_allow_adds` are inside the digest, so the call confirms exactly what will be sent and what an "always allow" would add ([trust-and-egress.md §3.9, §3.10](trust-and-egress.md#310-exact-operation-binding)). The binding rules (tool identity, deployment and account identities, referenced files, the operation digest the permit carries and the broker recomputes) belong to trust-and-egress.md; the view shows them and the check in §8.5 enforces equality.

### 9.3 Approval lifecycle: the operator's view

**At the CLI.** The approver finds the request in the inbox, reads the rendered view, decides.

```text
$ pukumahi inbox
AGENT     REQUEST  KIND      WAITING  EXPIRES  SUMMARY
coder     hr_8F2K  approval  4m       23h56m   external: git_push agent/issue-482 (github.com/acme/shop)
security  hr_3Q7M  question  1m       3h59m    "Which environment should the scan target?"

$ pukumahi approve hr_8F2K --agent coder
Request hr_8F2K   approval   effect class: external   egress: yes
Agent coder   run_5G1   work item wi_9KD2   correlation issue-482:code:1
Triggered by  n8n-factory via n8n-coder   ingress trust external
Tool          git_push   definition sha256:4c1e…
Arguments     repository=https://github.com/acme/shop.git  commit=c3f1…  branch=agent/issue-482  (stored Session entry 212, scrubbed)
Operation     git.push https://github.com/acme/shop.git  refs/heads/agent/issue-482 -> c3f1…   digest sha256:7d2e…
Files         change.patch sha256:8c0a…
Policy        sink rule 5: not in auto_effects   (static policy external: never)
Expires       2026-12-16 10:03 UTC   on expiry: deny
Always allow  would add to acme-repos: git.push refs/heads/agent/*   (allow once changes no policy)
args_hash sha256:9a07…   view_digest sha256:e31b…
Allow once, always allow, or deny? [o/a/N] o
Allowed once by alice. The Run will resume.
```

**Inspect.** `pukumahi requests show <id>` prints the request's rendered view, and `pukumahi inspect <run_id>` shows what the Run was sent and returned ([operations.md §6.8](operations.md#68-inspecting-runs)); both are read-only and need only the `viewer` role. Neither has an approve or answer control: a decision or answer is made only with `pukumahi approve` or `pukumahi answer`.

**Notice to the orchestrator.** When a request opens, the data service writes an `pukumahi.human_request.opened` event to the agent's `events` callbacks, delivered like any other event ([§4](#4-delivery-protocol)). The event carries the request ID, kind, agent, expiry, the Run ID as an inspect reference and the command to run (`pukumahi approve <id>` for an approval, `pukumahi answer <id>` for a question). The orchestrator may post a notice (a chat message, an email) with that ID and command; the person reads the request with `pukumahi requests show <id>` (and the Run with `pukumahi inspect <run_id>`) and decides with `pukumahi approve` or `pukumahi answer` as themselves. The event is information: it carries no decision, and nothing the orchestrator sends can approve (R7).

* **Race.** Two principals deciding at once: the compare-and-set on `state='open'` leaves one winner; the other gets `409 request-closed` naming the winner.
* **After the decision.** An approval resumes the parked Run when every request of the park is resolved (execution.md §6.2). A denial appends a `tool_result` `{is_error: true, "denied by an operator"}`; the principal ID stays in the audit row, not in the Session. The optional comment is not in the result; the approver's free-text comment, if any, reaches the Context after the results as a data block stamped at the approver's credential ceiling (`operator`), as for a question answer (R8; execution.md §6.4).

### 9.4 Question lifecycle

A question exists so a person can reply with information, not authority. Any principal holding `approver` or `admin` for the agent may answer it.

**What the person sees** (`pukumahi answer`; `pukumahi requests show` prints the same text):

```text
coder (run run_5G1) asks:
  ┃ Which environment should the scan target?  (agent-written text)
  choices: staging | production | free text | decline
This answer is information for the agent. It cannot approve anything.
```

The question text is agent-written and untrusted. It is rendered by the CLI as plain text in a quoted block under that fixed framing line, with links shown but not followed, and truncated at `max_prompt_chars`. The person picks an option or types free text (up to `max_answer_chars`), or **declines**, which gives the agent "declined": `pukumahi answer hr_3Q7M --text "staging"`. The orchestrator learns of the question through the same `pukumahi.human_request.opened` event as for an approval.

**What the system does with the answer.** `POST …/requests/{id}/answer`, in one transaction:

1. CAS on `state='open'` and `kind='question'` (the endpoint refuses an approval request: `409 wrong-kind`).
2. Check `may_answer` ([§8.5](#85-the-authorisation-function)): the actor holds `approver` or `admin` for the agent. Any other principal gets `403`.
3. Write the `tool_result` for the `ask_user` call **in this transaction, by the data service**, as a data block stamped at the answering credential's ceiling (`operator`) (R8). The Harness never labels it; execution.md I8 holds because this is one of the "data layer writes the result" exits of execution.md §6.4.
4. Mark the request answered, move the Work item `parked → resumable` when it was the last open request, write the audit row.

**What the answer can never do.** It cannot approve a tool call (separate endpoint, separate kind, composite foreign key in §9.2). If the answer says "yes, run `rm -rf`", the agent still needs a separate `approval` for that call from someone who holds the role. Free text cannot smuggle authority because there is nothing in the data model that reads it as authority.

**Limits.** At most `questions.max_open` (5, *proposal*) questions are open per agent; an agent at the cap gets "too many open questions" and continues without asking. Questions count towards the parked bounds of execution.md §6.5. `questions.default_timeout` (4 h, *proposal*), at most `human_requests.max_timeout`.

### 9.5 State machine and exits

Extends execution.md §6.3. States of one request:

```mermaid
stateDiagram-v2
    [*] --> open: park transaction
    open --> answered: approve decision, or question answer
    open --> denied: deny decision (approval only)
    open --> declined: the answerer declines (question only)
    open --> expired: data-layer timeout
    open --> cancelled: Run or Work item cancelled
    open --> invalidated: policy, definition or deployment changed
    answered --> [*]
    denied --> [*]
    declined --> [*]
    expired --> [*]
    cancelled --> [*]
    invalidated --> [*]
```

The exits of a request, who writes each result entry, and the question rows (answered, declined, expired under `no_answer`) are owned by [execution.md §6.4](execution.md#64-every-exit-appends-a-tool-result); this document does not repeat the table.

### 9.6 Events and inbox

* **Events** go to the agent's `events` callbacks as `pukumahi.human_request.opened` and `…resolved`, built in the park and answer transactions (outbox pattern). They carry the request ID, kind, agent, expiry, the Run ID as an inspect reference and the command to run; the person reads the request with `pukumahi requests show` and `pukumahi inspect`. They are never digested or suppressed.
* **Common inbox.** `pukumahi inbox` and `GET /v1/operator/requests?state=open` return open requests across every agent the caller may act on, with kind, age and expiry.
* **Expiry** raises the operations.md alert (`AoHumanRequestExpiredDeny`) for approvals through the `events` callbacks.

### 9.7 Abuse cases

| Attack | Mitigation |
|---|---|
| A compromised orchestrator posts a misleading notice for a request | The event carries identifiers and a command name, not an instruction; the person authenticates as themselves and reads the request rendered by the data service from the stored Session entry; nothing the orchestrator sends can decide a request (R7) |
| An agent writes a question that phishes ("paste your API key") | Fixed framing line; plain text; no link unfurling; the answer is a data block and cannot become authority; secret scrubbing runs on answers before the model sees them (operations.md §4); an operator alert fires if a scrub rule matches an answer |
| An agent floods the operators with requests | The per-agent open-request cap: every open request belongs to a parked Run, so `max_parked_runs` (execution.md §6.5) bounds approvals, and `questions.max_open` bounds questions |
| An orchestrator token leaks | It can submit and read its own Results within its rate, source and Budget limits, as `external`; it cannot approve, answer, read audit or touch other agents; revoke it and rotate |
| A callback URL is redirected to an attacker | Callbacks are operator-registered; a Trigger names a callback by ID only; no redirects; the broker's destination entry |
| Replay of a signed delivery | Timestamp tolerance, delivery ID, `(agent, result_id)` dedup at the receiver |
| Enumeration of correlation IDs | `results.read:own` scoping; `404` for others' IDs |

---

## 10. Audit model

Every action in this document is an audit event. Events are append-only rows in the per-agent audit log ([operations.md §3.6](operations.md)); the operator listener also writes cross-agent events to a fleet table for `pukumahi audit`. Only the ledger outside the databases is hash-chained ([data-platform.md §5.4](data-platform.md#54-the-ledger)).

```text
audit_events(seq, at, agent, action, subject_type, subject_id,
             actor jsonb, correlation_hash NULL, work_item_id NULL,
             detail jsonb)
```

**Actor.** Identifies the person, when there is one, by an opaque principal ID (never a name), and records how the call reached the system. `network.source` is the one address field.

```json
{
  "person": { "principal_id": "prn_4K9X", "key_id": "key_2M7", "token_id": "tok_3C1" },
  "credential": null,
  "network": { "listener": "operator", "source": "10.1.2.3" }
}
```

A service credential's actor has `person: null` and a `credential` naming it (`{credential_id, kind: "service", principal_id}`). An operator's actor has `credential: null`: an operator token is a 15-minute token with no credential row, and `token_id` is its `jti`.

| Area | Events (action names) | Detail recorded |
|---|---|---|
| Triggers | `trigger.accepted`, `trigger.duplicate`, `trigger.rejected` | source, credential, correlation hash, fingerprint prefix, trust stamped; rejection reason |
| Results | `result.created`, `result.read`, `results.listed`, `result.replayed`, `result.erased` | status, outcome type, `result_id`, schema hash; replay author |
| Deliveries | `delivery.attempt`, `delivery.delivered`, `delivery.exhausted`, `callback.paused`, `callback.resumed`, `callback.secret_rotated` | attempt, response status, latency, error class; never a body |
| Artefacts | `artefact.published`, `artefact.fetched`, `artefact.expired` | sha256, bytes, credential |
| Human requests | `request.opened`, `request.answered`, `request.denied`, `request.declined`, `request.expired`, `request.cancelled`, `request.invalidated` | kind, `args_hash`, `view_digest`, operation digest, effect class, tool definition hash, decision (`allow_once`, `always_allow`, `deny`), comment length, answer SHA-256 and length (never the text), result entry ID, refusal reason |
| Identity | `principal.added`, `principal.key_added`, `principal.key_removed`, `principal.role_granted`, `principal.disabled`, `token.issued`, `credential.rotated`, `grants.deployed`, `auth.denied` | principal, key ID, role and agent scope, token ID, file hash and diff for grants |
| Egress | `egress.always_allowed`, `egress.config_deployed` | destination, the effect added, request ID, principal, config version and diff ([trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)) |
| Controls | `work.cancelled`, `work.unblocked`, `work.abandoned`, `parked.expired` | as execution.md §4.5 |

* **What the approver saw is recoverable.** An approval row stores the `view_digest` and the request keeps its immutable `view`; the audit event references both, so a review can show the exact rendering that was decided on and by whom.
* **Content is not copied into audit.** Prompts, answers and arguments live in the Session and the request row, where redaction reaches them; audit keeps hashes, lengths and IDs. A correlation ID is stored only as its keyed hash (`correlation_hash`), so an erasure has nothing in audit to rewrite for it; `pukumahi audit --correlation` hashes the ID it is given. The only personal data in an audit row is the opaque principal ID and `network.source`: erasing an operator subject pseudonymises the control-plane principal record and clears `source` on that principal's rows ([data-platform.md §6.1](data-platform.md#61-reach)), so audit is rewritten for that one field and for no content.
* **Ledger.** Key additions, role grants, key removals, principal disables, role reductions and erasures are security records written to the ledger before the database commit once it exists (M5; [data-platform.md §5.4](data-platform.md#54-the-ledger)). Approvals are not ledgered: after any restore every open or answered approval is invalidated and open questions are held ([data-platform.md §5.3](data-platform.md#53-restore-procedure-fleet-to-a-point-in-time)). Correlation bindings and Results are not ledgered ([data-platform.md §5.5](data-platform.md#55-what-a-restore-can-repeat)).
* **Queries.** `pukumahi audit --request hr_8F2K`, `--principal prn_4K9X --since 7d`, `--correlation issue-482:code:1`, `--credential n8n-coder`. Role `admin`.

---

## 11. CLI

Authentication: `pukumahi keygen` creates the operator's Ed25519 key pair once (private key in the OS keychain where available, else a `0600` file); `pukumahi login --server https://pukumahi.example.internal` reads the server's platform ID, prints it for confirmation and pins it (the CLI refuses an ID already pinned to another server), then signs in to check it ([§8.1](#81-principals-and-tokens)). Every command signs a fresh login assertion for a 15-minute token when it has none that is still valid, so no long-lived token is stored. `PUKUMAHI_AGENT` or `--agent` selects the agent where the command needs one. Machine-readable output with `--json`.

### 11.1 `pukumahi run`

```text
pukumahi run --agent A [--source S] [--correlation-id C] [--callback ID] [--file PATH] [--wait [--timeout 30m]] TEXT
```

Submits a Trigger as an operator principal: `POST /v1/operator/agents/{a}/triggers` on the operator listener with the caller's operator token (role `admin`). The Trigger is stamped `operator` trust ([§6](#6-trust-across-agents)); `TEXT` (or `--file`) becomes a `text` part named `task`. `--source` names a Trigger source declared in `agent.yaml` (default `cli`, in the starting shape of §13). `pukumahi run` always sets a correlation ID (`--correlation-id`, else it mints `run-<ulid>`), so the Result is readable with `pukumahi results get` and `--wait` can poll it. `--callback` names a registered results callback of the agent (M2). `--wait` behaves as `pukumahi results get --wait` (§11.4) and has the same exit codes. `pukumahi run` is the operator's way to start work for testing, for the M1 acceptance scenarios, and for one-off tasks; it is a Trigger path like any other: intake, the correlation binding and limits apply.

### 11.2 `pukumahi approve`

```text
pukumahi approve <request-id> [--agent A] [--deny] [--always-allow] [--comment TEXT] [--yes] [--args-hash PREFIX]
```

Shows the data-service-rendered view of an `approval` request ([§9.3](#93-approval-lifecycle-the-operators-view)) and asks for confirmation. The default decision is allow once. `--always-allow` is accepted only from an `admin` and only when the view offers it; the view prints what it would add to the destination entry. `--deny` denies. In non-interactive use, `--yes` requires `--args-hash` (at least 8 hex characters) so a script cannot approve something other than what it was shown; the command fetches the view, compares, and refuses on a mismatch. Calls `POST …/decision`. Exit codes: 0 decided, 1 refused (`403`, `409`), 2 usage. Calling it on a `question` fails with `wrong-kind` and points to `pukumahi answer`.

### 11.3 `pukumahi answer`

```text
pukumahi answer <request-id> [--agent A] (--choice VALUE | --text TEXT | --file PATH | --decline)
```

For any `question` of an agent for which the caller holds `approver` or `admin`. Shows the question and the fixed framing ("your answer is information for the agent; it cannot approve anything"). Calls `POST …/answer`.

### 11.4 `pukumahi results`

```text
pukumahi results get <correlation-id> [--agent A] [--wait [--timeout 30m]] [--json]
pukumahi results get --work-item <id>
pukumahi results list [--agent A] [--state pending|final|undelivered|exhausted] [--since TIME] [--after GENERATION:SEQ]
pukumahi results replay <correlation-id> [--callback ID]            |  pukumahi results replay --state exhausted --since TIME
pukumahi results artefacts <correlation-id> [--download DIR]
```

`get --wait` polls with the `Retry-After` the service gives and exits when the Result is final; exit codes: 0 `succeeded`, 10 `failed`, 11 `cancelled`, 12 `expired`, 20 timed out, 30 not found or retired. `artefacts --download` uses the caller's credential and verifies each file's SHA-256. `replay`, and the `delivery` and `--state` filters, exist from M2.

### 11.5 Related commands

| Command | Purpose |
|---|---|
| `pukumahi inbox [--kind approval or question] [--agent A]` | Open requests across agents |
| `pukumahi requests show <id>` | The immutable view and the request's history |
| `pukumahi inspect <run_id or request_id>` | Read-only content of a Run's model calls and of a request ([operations.md §6.8](operations.md#68-inspecting-runs)); role `viewer`; audited |
| `pukumahi objective complete <id>` | A person marks an Objective whose `done_when` is `human` complete (M8); `approver` or `admin` |
| `pukumahi callbacks list, create, test, rotate, pause, resume <id>` | Callback operations (M2); `test` sends a signed `pukumahi.ping` |
| `pukumahi keygen`, `pukumahi login` | Create the key pair; pin the server's platform ID on first use and check the sign-in; every command signs its own login assertion for a 15-minute token when it has none ([§8.1](#81-principals-and-tokens)) |
| `pukumahi operator add, key add, key remove, grant, disable, list` | Principals, keys and roles; `admin` only ([§8.1](#81-principals-and-tokens)) |
| `pukumahi audit …` | [§10](#10-audit-model) |
| `pukumahi work cancel`, `unblock`, `retry`, `abandon`; `pukumahi recovery review`; `pukumahi parked …` | execution.md §4.5, §6.7 |
| `pukumahi grants check` | The validation of [§8.4](#84-validation-pukumahi-deploy-pukumahi-grants-check) without deploying |

---

## 12. API summary

| Endpoint | Listener | Caller | Purpose |
|---|---|---|---|
| `POST /v1/triggers` | intake | service | Submit a Trigger |
| `PUT /v1/blobs/{sha256}` | intake | service | Upload an attachment (ownership by full upload) |
| `POST /v1/work/{cid}/cancel` | intake | service (own) | Cancel a correlated Work item |
| `GET /v1/results/{cid}` | intake | service | One Result, its erased form, or pending state |
| `GET /v1/results?after=&limit=` | intake | service | Reconcile in commit order; cursors are `generation:seq` |
| `GET /v1/artefacts/{id}` | intake | service | Artefact download under the caller's bearer token and grant |
| `GET /v1/result-schema` | intake | service | The declared fields schema and versions |
| `POST /v1/operator/agents/{a}/triggers` | operator | operator (`admin`) | Submit a Trigger as an operator (`pukumahi run`) |
| `GET /v1/operator/agents/{a}/results/{cid}`, `…/results?after=`, `…/artefacts/{id}` | operator | operator (`viewer`) | The operator forms of the Result and artefact reads (`pukumahi results`) |
| `GET /v1/operator/requests` | operator | operator | Inbox across agents |
| `GET /v1/operator/agents/{a}/requests/{id}` | operator | operator | The immutable view |
| `POST /v1/operator/agents/{a}/requests/{id}/decision` | operator | operator | Approve or deny an `approval` |
| `POST /v1/operator/agents/{a}/requests/{id}/answer` | operator | operator | Answer a `question` |
| `POST /v1/operator/agents/{a}/results/{cid}/replay` | operator | operator (`admin`) | Replay a delivery (M2) |
| `…/callbacks/{id}/test`, `…/pause`, `…/resume`, `…/rotate` | operator | operator (`admin`) | Callback management (M2) |
| `GET /v1/operator/audit` | operator | operator (`admin`) | Audit queries |
| `POST /v1/operator/login`, `GET /v1/operator/platform` | operator | none: login is a signature by a registered key; the platform route returns the platform ID and listener name | Key-pair sign-in by one signed assertion; the only operator routes that take no token ([§8.1](#81-principals-and-tokens)) |
| `POST /v1/operator/principals`, `PATCH …/{name}`, `POST …/{name}/keys`, `DELETE …/{name}/keys/{key_id}` | operator | operator (`admin`) | `pukumahi operator add`, `disable`, `grant`, `key add`, `key remove` ([§8.1](#81-principals-and-tokens)) |

Writes accept `Idempotency-Key` (TD-6), except Trigger submission (`POST /v1/triggers` and `POST /v1/operator/agents/{a}/triggers`), whose idempotency is the permanent correlation binding of [§2.5](#25-correlation-and-dedup). `…/decision` and `…/answer` are also idempotent through the compare-and-set, and repeating a call that already won returns the same response. The `Idempotency-Key` header is an IETF Internet-Draft (draft-ietf-httpapi-idempotency-key-header-09, not an RFC) that TD-6 already follows by convention.

`decision` body (approval): `{"decision": "allow_once" | "always_allow" | "deny", "args_hash": "sha256:…", "view_digest": "sha256:…", "comment": "…"}`. `answer` body (question): `{"choice": "staging"}`, `{"text": "…"}` or `{"declined": true}`. Responses: `200 {request_id, state, remaining_open, work_item_state}`; errors `403 not-authorised` (with the failed clause), `409 request-closed` (naming the winner), `409 view-mismatch`, `409 args-mismatch`, `409 wrong-kind`, `422`. The result list returns `409 cursor_generation_stale` for a cursor whose generation differs from the current one ([§4.6](#46-replay-lookup-and-reconciliation)).

---

## 13. Capacity and parameters

Per agent (decision 5; [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md)): 500 Runs a day, 10 Triggers a second in bursts, about 20 model calls a Run. Everything below is a target until measured.

| Quantity | Derivation | Value |
|---|---|---|
| Results | one per terminal Work item; correlated Triggers are a subset of Runs plus expiries and cancellations | at most about 500 a day, so 0.006 per second on average |
| Intake burst | the decision; the token bucket of §2.6 and execution.md `Q_cap` bound it | 10 per second; sustained burst of 60 s is 600 Triggers, more than a day's Runs, so bursts above the queue cap are rejected, not accepted and dropped |
| Deliveries (M2) | one per results callback per Result, plus replays; during a 72 h receiver outage up to 10 attempts per delivery | about 500 to 1,000 rows a day; up to about 15,000 attempts (1,500 rows, 10 attempts each) in the worst outage |
| Result row size | typical 8 KiB, cap 32 KiB fields plus 4 KiB summary | 4 MiB a day typical, 18 MiB a day worst; 90 days is about 360 MiB typical, 1.6 GiB worst, per agent; counts toward operations.md R-G3 quotas |
| Tombstones | one per correlation ID | about 180,000 a year; negligible |
| Operator API | approvals, answers, inbox reads | tens a day per agent; rate-limited at 5 per second per principal |
| Reads | orchestrator `GET` and list | 2 per second per credential; at least 5 s between polls of one ID |
| Result sequence | the `result_counter` row, locked last in the terminal transaction | at 500 a day the lock is held for milliseconds |

**Parameters (proposals).**

| Parameter | Default | § |
|---|---|---|
| Correlation ID length and charset | 200, `[A-Za-z0-9._:~-]` | 2.2 |
| Trigger body, text part, parts | 256 KiB, 64 KiB, 32 | 2.2 |
| Attachments per Trigger | 10, 25 MiB | 2.2 |
| `fields`, `summary`, artefacts per Result | 32 KiB, 4 KiB, 20 | 3.3 |
| `max_repair_turns` | 2 | 3.3 |
| `blocked_result_timeout` | 24 h | 3.1 |
| Result retention, tombstone | 90 days, permanent | 3.7 |
| Retry schedule, window, attempt timeout | §4.4 table, 72 h, 15 s | 4.4 |
| Webhook timestamp tolerance | 5 min | 4.3 |
| Callback `max_in_flight` | 4 | 4.7 |
| Circuit breaker | 10 consecutive failures, 10 min | 4.4 |
| Artefact retention, size | 30 days, 50 MiB / 200 MiB | 5 |
| Operator token lifetime | 15 min | 8.1 |
| Login assertion window | ±60 s | 8.1 |
| Service credential lifetime | 90 days | 8.1 |
| `max_prompt_chars`, `max_answer_chars` | 1,000, 4,000 | 9.4 |
| `questions.max_open` (open questions per agent) | 5 | 9.4 |
| Question timeout | 4 h (at most `human_requests.max_timeout`, 7 d) | 9.4 |

`agent.yaml` additions (starting shape; the whole configuration schema is architecture.md's):

```yaml
triggers:
  sources:
    cli:         { }
    n8n-factory: { rate: { burst: 10, per_second: 2 } }
result: { … }                         # §3.3
human_requests:
  default_timeout: 24h
  on_timeout: deny
  max_timeout: 7d
  questions:
    default_timeout: 4h
    on_timeout: no_answer             # or cancel_run
    max_open: 5                       # open questions per agent
    max_prompt_chars: 1000
    max_answer_chars: 4000
```

---

## 14. Acceptance tests

Run against the real data service and Postgres with the faux provider and a recording HTTP receiver. Every row names its milestone; a test whose parts land in different milestones is split into lettered subcases. C24 is the two-agent slice that follows M4: an exchange through the real contract using n8n as the client. Numbers are stable across revisions, so some are unused.

| # | Milestone | Test |
|---|---|---|
| C1 | M1 | Three Triggers with three correlation IDs submitted together yield three Work items and three Results; none is merged (R2) |
| C2 | M1 | Ten concurrent Triggers with one correlation ID and one fingerprint yield one Work item and one Result; nine get `200` |
| C3a | M1 | Same ID, different fingerprint: `409`. Same ID, same fingerprint: `200`, the original handle |
| C3b | M2 | Same ID, same fingerprint, different `callback`: `200`, stored callback unchanged |
| C3c | M1 | A Trigger with no `correlation_id` is `422 correlation-required`; `pukumahi run` without `--correlation-id` mints one |
| C4 | M1 | A Trigger carrying `delivery`, `dedup_key` or `coalesce` is rejected as an unknown field; no Trigger is merged into a queued Work item or steered into a running Run |
| C5a | M1 | A quiet success (`nothing_to_report`) creates a Result readable by `GET` |
| C5b | M2 | The same quiet success is delivered to the `results` callback |
| C6 | M2 | Kill the data service between the terminal commit and the first attempt: the delivery happens after restart; no second `results` row (R1) |
| C7 | M2 | A receiver failing five attempts then succeeding: one effective processing; `delivery_id` constant; each attempt validly signed (Standard Webhooks, no other signature header); timestamps rise; no two attempts in flight at once |
| C8 | M2 | A receiver answers `2xx` and then loses the event before processing: the delivery is complete and is not redelivered; the router's start-up resume of `pending` inbox entries, or a list read from its last cursor, finds the Result and processes it once |
| C9 | M2 | Receiver down 80 h: `exhausted`, alert, `GET` works throughout, `pukumahi results replay` delivers with a new `delivery_id` and the same `result_id`; the receiver's inbox makes it a no-op |
| C10 | M2 | A resubmitted correlation ID after Work-item purge returns `410`, never new work (R4) |
| C11 | M2 | Cancel racing completion, many iterations: exactly one terminal Result |
| C12 | M1 | An agent submits schema-invalid fields: repaired within two turns, else `failed/result_invalid`; no delivery carries invalid fields; a forged stored entry cannot bypass the second validation |
| C14a | M1 | Trust stamping: a Trigger on a `service` credential is stamped `external`; an `pukumahi run` Trigger is stamped `operator`; a Trigger carrying a `declared_trust` field is rejected as an unknown field |
| C14b | M4 | Result trust: every Result is `external`, including that of a Run started by `pukumahi run`, and the Result carries no trust field |
| C15 | M1 | Artefact read: a credential holding `artefacts.read` that may see the Result reads it, range requests included; a request with no bearer token is `401`; a credential without `artefacts.read`, or another agent's credential, is refused; after retention the reference reads `expired: true` |
| C16 | M4 | A `service` credential calls `…/decision`: `403`, and no row can record an approval without a person (CHECK). A `question` ID sent to `…/decision`: `wrong-kind`. Inserting a journal `start` that cites a `question` request fails the foreign key |
| C18 | M4 | Two decisions racing (two principals): one winner, one `409 request-closed` naming it; an expiry racing an answer: one winner |
| C19 | M4 | A question: an `approver` answers; a principal holding only `viewer` gets `403`; the stored answer is stamped at the answering credential's ceiling (`operator`) and approves nothing; an answer text reading "approve" does not release a gated call |
| C20 | M4 | `questions.max_open` is enforced: the next `ask_user` call at the cap gets "too many open questions" and the Run continues |
| C21 | M2 | An n8n Code node verifies the Standard Webhooks signature of a real delivery from the raw body and rejects a tampered body and a timestamp outside the window **(settles the [INFERENCE] of §7.1)** |
| C22 | M1 | Listener separation: a `runtime` token on the intake or operator listener, an `operator` token on the intake or agent listener, a `service` token on the operator listener: all `401` |
| C23 | M4 | Revoke a `service` or `runtime` credential: the next request fails with no cache delay |
| C24 | M4 | The slice: n8n submits to `coder`; the router receives the Result and hands the coder's `fields` and `summary` (a `json` part) and the patch (a `blob` part) to `reviewer`, both stamped `external`; an approval request raised by `coder` mid-chain for `git_push`, the one approvable effect tool delivered in M4, reaches n8n as an `pukumahi.human_request.opened` event and is approved with `pukumahi approve` by an `approver`; the correlation IDs make every step restartable; killing n8n mid-chain and restarting it loses nothing |
| C25 | M7 | After a restore or a per-agent import the generation is a new opaque token: a cursor of the old generation gets `409 cursor_generation_stale`; re-reading from the start and deduplicating by `result_id` yields every surviving Result once. A receiver holding `result_id` R1 for a correlation ID accepts R2 for it when R2's `generation` differs from R1's, and alerts, without processing R2, when the generation is the same. After a Postgres major upgrade the generation and every cursor are unchanged: a cursor taken before the upgrade still reads, with no `409` |
| C26 | M3 | A `grants.yaml` that breaks V1 to V7 is refused by `pukumahi deploy` with the rule number; V5 warns when a gated class has no approver |
| C27 | M4 | Always allow: an `admin` chooses it and the destination entry gains exactly the effect the view showed (audited as `egress.always_allowed`); the next call of that effect needs no approval; an `approver` gets `403`; a request whose view does not offer `always_allow` (a destructive effect, a skill install) refuses the decision; approvals given earlier stay valid |
| C28a | M3 | Callbacks: a `service` credential cannot register one; a callback whose URL falls under no `outcome_callback` entry is refused by `pukumahi deploy` (V2); a Trigger cannot name a URL; the delivery module holds no database credential and its only route out is the broker |
| C30 | M7 | Erasure of a Result: lookup, list and replay serve the erased form (`result_id`, `correlation_hash`, `status`, `erased_at` and no content, no plain correlation ID); the correlation binding stays; the erased row takes a new `result_seq`, so a list from an earlier cursor returns it, and its ETag changes; each bound `results` callback receives one `pukumahi.result.erased` event with its own event ID; erasure requires `admin` |
| C31 | M2 | A correlated item blocked past `blocked_result_timeout`: exactly one `pukumahi.work.blocked` event reaches the `results` callback and the operators are alerted; the item stays blocked and no Result exists; abandoning it creates `failed/operator_abandoned` |
| C32 | M2 | Router crash: kill it between the next-step submission and marking the entry `processed`; on restart the `pending` entry is resumed, the repeated submission is `200`, one next-step Work item exists, and the entry is marked `processed` once |
| C33a | M1 | `pukumahi run`: stamps `operator` trust; `--wait` exits with the Result's code; the Result is readable with `pukumahi results get`; a `service` token on the operator route is `401` |
| C33b | M4 | Role matrix: a `viewer` cannot decide; an `approver` cannot run or choose always allow, and a non-admin token cannot change roles (`pukumahi operator grant` is refused) while an `admin` token can |
| C34 | M7 | Tombstone dominance: an `pukumahi.result.erased` delivery reaches a receiver before a delayed full `pukumahi.result.final` of the same `result_id`: the receiver's per-`result_id` record holds the higher `result_seq`, so the delayed delivery is discarded and creates no inbox entry or content; a replay of the full Result after erasure is discarded the same way |
| C35a | M1 | Sign-in: `pukumahi login` posts one signed assertion `{pukumahi-login/1, platform_id, listener, key_id, issued_at, nonce}` made with the bootstrap admin's key and receives a 15-minute token; an assertion whose `issued_at` is more than 60 s from the server's clock, one naming another platform or listener, an unregistered key and a wrong signature each get `401`, indistinguishably, and are audited; on first use the CLI prints the platform ID for confirmation and refuses to pin an ID already pinned to another server, so a hostile server that relays another platform's ID gets no signature; an assertion presented again within its window is accepted (the documented residual) |
| C35b | M4 | `pukumahi operator add` registers a second principal with its key; `pukumahi operator key remove` stops new tokens for that key, a token issued under it is refused on the next request (its `kid` is no longer registered) and a ledger record is written; a non-admin token cannot register a key; after a lost key an `admin` registers a new one and the principal signs in again |
| C36 | M4 | Service principal ownership: credential A of a service principal submits a Trigger whose Run parks for approval; the credential is rotated (B active, A revoked) and the router restarts; with B the same correlation ID returns `200` (not `403`), `results.read:own` reads its Result (not `404`) and `work.cancel_own` cancels it; a second service principal of the same agent gets `403` and `404` for those IDs; the audit rows name the issuing credential |

---

## 15. External facts relied on

Checked on 2026-12-15 from the pages below. "Not found" means the documentation page was read and does not list the capability.

| Fact | Source |
|---|---|
| n8n Webhook node: authentication Basic, Header, JWT, n8n user OAuth2 (HMAC signature verification not found among them); **Raw Body**, IP allowlist, "Only Run If", response modes (immediately, last node, Respond to Webhook node); maximum payload 16 MB by default | [n8n Webhook node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/) |
| n8n Crypto node has an **Hmac** action (SHA-256 among others; hex or base64 output; a secret from a Crypto credential) | [n8n Crypto node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.crypto/) |
| Kestra Webhook trigger: URL contains a secret `key`; GET, POST, PUT; `fetchType`; `signature` (HMAC-SHA1/256/512 over the raw body, configurable header and prefix, hex only, `401` and no execution on failure, v2.0.10 or later); "a valid signature does not stop the same signed request from being sent again"; interpolating request values into script `commands` executes them, pass them through `env` | [Kestra Webhook trigger](https://kestra.io/docs/workflow-components/triggers/webhook-trigger) |
| Kestra `system.correlationId`: set at execution creation, immutable, Enterprise and Cloud; webhook flows use a custom label; the duplicate check "is not atomic", so uniqueness should be enforced where the execution is triggered | [Kestra idempotency guide](https://kestra.io/docs/how-to-guides/idempotency) |
| Standard Webhooks v1.0.0: headers `webhook-id`, `webhook-timestamp`, `webhook-signature`; symmetric signature is `base64(HMAC-SHA256(key, "id.timestamp.payload"))` with `v1,` prefix and a `whsec_` secret of 24 to 64 bytes; several space-separated signatures allow rotation; constant-time comparison; timestamp tolerance; `webhook-id` as idempotency key; retries with exponential backoff and jitter over days (example schedule to 75 h); timeout 15 to 30 s; `2xx` success, `3xx` failure, `410` disables the endpoint, `429`/`502`/`504` throttle; SSRF guidance; payloads under about 20 KB | [Standard Webhooks specification](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) |
| JSON Canonicalization Scheme: deterministic property ordering and ECMAScript number serialisation within the I-JSON subset; an informational RFC | [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) |
| `Idempotency-Key` is still an Internet-Draft (draft-ietf-httpapi-idempotency-key-header-09, November 2026); it describes a payload fingerprint, and reuse of a key with a different payload is an error | [IETF datatracker](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) |
| Transactional outbox: the publisher can send more than once, so consumers must be idempotent | [microservices.io](https://microservices.io/patterns/data/transactional-outbox.html) |

Not verified against a primary source (**[INFERENCE]**): that n8n has no documented incoming-webhook HMAC check beyond what is listed and that a Code node can verify a Standard Webhooks signature in a given deployment (tested by C21); that Kestra cannot verify Standard Webhooks with its built-in check (derived from the two documented formats, hex over the body versus base64 over `id.timestamp.body`). Kestra is documented and not tested in v1: the polling router of §7.3 is untested.

---

## 16. Open

| Item | What is open | Milestone | Written to work either way |
|---|---|---|---|
| Erasure outside the platform | Orchestrator-side copies of Results and artefacts are outside the guarantee; whether n8n or Kestra integrations that honour the `pukumahi.result.erased` event and the erased form are shipped | M7 | The platform side is complete (§3.7); `pukumahi delete` reports which callbacks received `pukumahi.result.erased` |
| Capacity model | The numbers of §13 and execution.md's `Q_cap` for 10 Triggers a second | M0.5 | Mechanisms independent of values |
| Unverified details | The n8n [INFERENCE] items at the end of §15 | M2 (C21) | Test C21; the Kestra items stay untested in v1 |

---

## 17. Later

Designed out of the current scope; each is built when a concrete need arrives.

* **Pattern B** (a waiting execution): an orchestrator execution that holds a resume URL and waits for the Result, with dynamic callback URLs supplied by a Trigger (`url_prefix` callbacks) and reattachment of a restarted execution's callback. Until then no Trigger supplies a URL. Pattern A needs none of it.
* **Cross-platform provenance** for Results: signed claims and published keys, when agents span deployments.
* **Public listeners and an ingress gateway** with built-in inbound adapters ([data-platform.md](data-platform.md)); Slack, GitHub and email stay the orchestrator's business until then.
* **SSO** for operators: OIDC token validation, claim mapping, session lifetime; the sign-in step of §8.1 is the only seam.
* **Quorum approvals**: a two-person rule for `destructive`; the compare-and-set of execution.md §6.3 assumes one decision per request.
* **Direct human delivery**: Results and events delivered to a person's Channel (chat, email) as an additive `deliveries` kind with its own policy. v1 tells people only through the orchestrator, from the Result and event deliveries it already receives.
* **Web viewer and approval page**: a browser view of Runs and requests (login, cookie session, content-security policy, HTML rendering) with approving and answering and a CSRF design. v1 has `pukumahi inspect`, `pukumahi requests show`, `pukumahi approve` and `pukumahi answer` only.
* **Approving from Slack**: an additive `via: relay` approval path. v1 has none: approvers use `pukumahi approve` and `pukumahi answer` ([§9.3](#93-approval-lifecycle-the-operators-view)).
* **Unattended deploy from CI**: `pukumahi deploy` is run by an `admin` principal with their own key in v1; a deploy credential for CI is built when asked for.
* **Steering**: merging a Trigger into a running Run through keyed Session threads. Keyed threads land in M8; v1 never merges or steers ([§2.5](#25-correlation-and-dedup)).
