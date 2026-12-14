# Orchestration and operators: the machine contract, operator identity and Human requests

Design for the boundary between an agent and the things around it: an external orchestrator (n8n, Kestra or a script) that submits work and needs one reliable answer back, and the people (operators and ordinary users) who approve effects and answer questions. It closes **CX2-06**, **FB2-12** and **FB2-15** from round 2 and supplies the mechanism that **CX2-02/FB2-02** and **FB2-06** need on this boundary. Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); [§0.4](#04-terms) lists the ones this document uses most. Findings are cited by ID: `CX-`/`FB-` from round 1 ([ledger](../reviews/rebuttal-ledger.md)), `CX2-`/`FB2-` from round 2 ([Codex](../reviews/codex-critique-2.md), [Fable](../reviews/fable-critique-2.md)).

Nothing here is implemented. Names of tables, endpoints, headers, CLI flags and files are indicative; the code owner finalises them. Numbers marked *proposal* are defaults the capacity model may change; the mechanisms do not depend on them. External facts were checked against the sources in [§16](#16-external-facts-relied-on); anything not checked is tagged **[INFERENCE]**. The maintainer decisions this design applies are in [§0.2](#02-maintainer-decisions-adopted); what is still open is in [§18](#18-open).

## Contents

0. [Scope, decisions, interfaces, vocabulary, invariants](#0-scope-decisions-interfaces-vocabulary-invariants)
1. [Actors, credentials and surfaces](#1-actors-credentials-and-surfaces)
2. [Trigger API](#2-trigger-api)
3. [Result](#3-result)
4. [Delivery protocol](#4-delivery-protocol)
5. [Artefact export](#5-artefact-export)
6. [Trust across agents](#6-trust-across-agents)
7. [Orchestrator integration: n8n and Kestra](#7-orchestrator-integration-n8n-and-kestra)
8. [Operators, service credentials and relays](#8-operators-service-credentials-and-relays)
9. [Human requests: approval and question](#9-human-requests-approval-and-question)
10. [Audit model](#10-audit-model)
11. [CLI](#11-cli)
12. [API summary](#12-api-summary)
13. [Capacity and parameters](#13-capacity-and-parameters)
14. [Acceptance tests](#14-acceptance-tests)
15. [Amendments to other documents](#15-amendments-to-other-documents)
16. [External facts relied on](#16-external-facts-relied-on)
17. [Findings closed](#17-findings-closed)
18. [Open](#18-open)

---

## 0. Scope, decisions, interfaces, vocabulary, invariants

### 0.1 What this document owns

**Owns:** the Trigger API as seen by an orchestrator; the **Result** (the machine record every **Work item** ends with) and its schema; the delivery protocol (callbacks, signing, retries, acknowledgement, replay, lookup); artefact export; the trust rules at the agent boundary (ceiling, attestation, minimum); operator principals, service credentials and relay integrations, and their place in `grants.yaml`; the two **Human request** kinds and their lifecycles; the audit model for all of these; the `ao approve`, `ao answer` and `ao results` commands.

**Does not own** (referenced, not duplicated): the Work-item state machine, fencing, parking and its resource bounds ([execution.md](execution.md)); credential tables, rotation and revocation, secret scrubbing, the external security ledger, alert rules ([operations.md](operations.md)); the runtime half of `grants.yaml`, token exchange, listeners and networks, the ingress gateway and its adapters, outbox tables, key storage ([data-platform.md](data-platform.md)); how sinks are gated (destination allowlists and `auto_effects`), a Run's **exposure**, the broker, and how approvals bind to tool calls ([trust-and-egress.md](trust-and-egress.md), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)); Memory trust and scopes ([memory.md](memory.md)). The contract as a decision is [ADR-0019](../adr/0019-orchestrator-contract-and-operator-principals.md).

### 0.2 Maintainer decisions adopted

| # | Decision | Realised in |
|---|---|---|
| 1 | **Orchestrator contract (CX2-06, FB2-12).** Triggers may carry a `correlation_id`. Triggers with different correlation IDs are never merged. Exactly one final result per correlation ID. Each Work item ends with a result in a versioned JSON schema: status, **Outcome** type, typed result fields the agent fills (declared per agent in `agent.yaml`), signed provenance and trust, artefact references. Delivery is an authenticated webhook to a registered callback, with retries, an idempotency key and acknowledgement, plus `GET /v1/results/{correlation_id}`. Artefacts are exported as signed, time-limited blob links readable only under the orchestrator's grant. Human notification policy never suppresses machine results | §2 to §5, §7 |
| 2 | **Operator identity (FB2-15).** Individual operator principals (named tokens now, SSO later). Service credentials (for example n8n) get scoped roles (submit Triggers, read results) and can never approve. Relayed approvals carry the end user's identity asserted by an operator-trusted integration (for example a Slack app with a user mapping in `grants.yaml`); the audit records person and relay. Two **Human request** kinds: `approval` (gates an effect; only operator principals with approve rights) and `question` (clarification; answerable by the addressed user, such as the Trigger's sender; the answer is user-trust input and can never approve an effect or raise trust) | §8 to §10 |
| 3 | **Cross-agent trust.** A trust ceiling per ingress credential (an orchestrator defaults to `external`); Outcomes carry signed provenance; the receiver takes the minimum; routing credentials are separate from operator authority | §6, §1.2 |
| 4 | **Topology A.** One data service routing by agent credential; one Postgres with a database per agent; an operator API on the data service; the `ao` CLI; `ao deploy` | §1 |
| 5 | **Capacity per agent.** 500 Runs a day; 10 Triggers a second in bursts | §13 |
| 6 | **Inbound Channels leave the Harness.** Webhook-style adapters run in the ingress gateway and polling connectors in their own containers; both reach the data service as ingress credentials with a ceiling ([data-platform.md §3.3](data-platform.md#33-inbound-channels-leave-the-harness)) | §1.1 to §1.3, §2.3 |
| 7 | **Approvals are allow once or always allow** (trust-and-egress.md §3.9). A person decides; a relay may carry only "allow once"; "always allow" is a direct operator call that updates the agent's egress config | §8.5, §9.3 |

### 0.3 Interfaces assumed from other documents

| Assumed interface | Source | Used in |
|---|---|---|
| A Work item reaches exactly one terminal state; the terminal transition writes the **Result** (which holds the **Outcome**) and its outbox rows in one transaction; terminal states are `done`, `failed`, `cancelled`, `expired` (and `merged` for steered items) | execution.md §3.2 | §3 |
| Parking: one Human request per gated call, answer-exactly-once by compare-and-set, every exit appends a `tool_result`, answers and expiry applied by the data service; controls (cancel, answer) are outside Run slots; parked-population bounds | execution.md §4.5, §6.2 to §6.5 | §9 |
| Intake (dedup, coalescing, rate limits, trust stamping) runs in the data service and returns 202, 200 for a duplicate, 429 or 503 with `Retry-After`; nothing is accepted and then dropped | architecture.md "Intake", execution.md §4.4 | §2 |
| Credential table, per-request revocation check, rotation with overlap, revocation written to the external ledger first, audit chain | operations.md §3.6, §3.7, R-B5 | §1.2, §8, §10 |
| The **ingress envelope** stamped by the data service on every Work item, immutable, carrying `actor_id`, `source_id`, scopes and `trust_ceiling` | memory.md MEM-7.1 | §2.3, §6 |
| A Run's **exposure** (the least-trusted input it has seen, Memory included) as a three-level value `operator > user > external`, with the `seen_external` mark; the effective trust of a Run is its exposure | trust-and-egress.md §1.4, [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) | §3.2, §6 |
| Approval binding to tool identity, arguments, deployment and destination (CX-07) is specified there; this document carries the hashes and checks them | trust-and-egress.md §3 | §9.5 |
| The ingress gateway (adapters, authentication), the agent, operator and internal listeners, the delivery worker (no database credentials), outbox tables, key storage | data-platform.md §1, §3 | §1.1 to §1.4 |
| Callbacks and header credentials are sinks: each callback sits under an `outcome_callback` destination entry in the egress config, and delivery leaves through the broker | trust-and-egress.md §2.7 | §1.4, §4.1, §4.9 |

### 0.4 Terms

Defined in [GLOSSARY.md](../../GLOSSARY.md): **Correlation ID**, **Result**, **Outcome**, **Callback**, **Attestation**, **Operator principal** (this document says *principal*), **Service credential**, **Relay**, **Ingress gateway**, **Delivery worker**, **Ceiling**, **Exposure**, **Lineage ID**. This document adds no terms of its own; [§15](#15-amendments-to-other-documents) records the status of the glossary and other amendments.

### 0.5 Invariants

| # | Invariant |
|---|---|
| R1 | Each Work item has exactly one Result, created in the same transaction as its terminal transition. Each correlation ID has exactly one Result. Both are unique constraints, not conventions |
| R2 | Triggers with different correlation IDs never merge. A correlated Trigger never merges with an uncorrelated one, and is never steered into another Run |
| R3 | A machine Result is delivered whatever the human notification policy says. Digests and suppression apply only to human notifications |
| R4 | A correlation ID is never silently reusable: it stays bound after the Work item's data is purged, and a late resubmission gets an error, not new work |
| R5 | Delivery is at least once, with a stable identity (`result_id`, `delivery_id`). Receivers deduplicate on `correlation_id`. Exactly-once delivery is not claimed |
| R6 | A Result is never amended or withdrawn. A correction is a new correlation ID |
| R7 | A service credential, or a relay asserting an unmapped identity, never produces an approval. Every approval names a person who holds the approve right |
| R8 | An answer to a `question` is data. It is stamped at most `user` trust and at most the Run's exposure, and it can never satisfy an effect gate, enforced by schema |
| R9 | Trust never rises across a handoff: it is the minimum of the credential ceiling, the declared trust, and every attestation |
| R10 | The runtime (Harness) holds no key or credential that can sign a Result, answer a Human request, assert an identity or read another agent's Results |

---

## 1. Actors, credentials and surfaces

### 1.1 Overview

```mermaid
flowchart LR
    subgraph Outside
        ORCH[Orchestrator: n8n, Kestra, script]
        SRC[Webhook senders: GitHub, Slack, generic]
        SLK[Relay: Slack app]
        OPS[Operator: ao CLI]
    end

    subgraph Platform
        GW[Ingress gateway<br/>adapters, authentication, cheap limits]
        CONN[Connector containers<br/>polling sources]
        DS[Data service: agent, operator and internal listeners]
        DW[Delivery worker<br/>no database credentials]
        BR[Broker<br/>egress]
    end

    H[Harness, one per agent<br/>no inbound port]
    PG[(Postgres: one database per agent)]

    ORCH -->|service credential| GW
    SRC -->|signed webhooks| GW
    CONN -->|service credential| GW
    SLK -->|relay credential| GW
    SLK -->|relay credential| DS
    OPS -->|operator token| DS
    GW -->|internal API, gateway assertion| DS
    H -->|runtime token| DS
    DS --> PG
    DW -->|claim and ack, internal API| DS
    DW -->|signed webhooks and events| BR
    BR --> ORCH
    BR --> SLK
```

One data service routes by credential: every credential except an operator token is bound to its agent(s), so a request needs no agent in its path; operator calls name the agent. Each agent still has its own database ([ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md), [ADR-0018](../adr/0018-one-data-platform-per-factory.md), topology A). The ingress listener of this document is the gateway of [data-platform.md §3.2](data-platform.md#32-the-ingress-gateway) in front of the data service's internal API. The template provides no messaging between agents: an orchestrator moves Results from one agent to the next ([§7](#7-orchestrator-integration-n8n-and-kestra)).

### 1.2 Credential kinds

All kinds share the table, state machine, per-request revocation check and ledger write of operations.md §3.6 (`agent_credentials`, extended with the kinds below; the table is the platform's `ao_control` table of [data-platform.md §4.2](data-platform.md#42-principals-and-credentials)). A secret is 256 random bits, stored as its SHA-256, shown once.

| Kind | Held by | Bound to | Rights (closed list) | Can never | Trust ceiling |
|---|---|---|---|---|---|
| `runtime` | the Harness | one agent | the runtime API (data-platform.md) | call the ingress or operator listener; sign; read Results | n/a |
| `operator` token | one named person | a principal; roles per agent ([§8](#8-operators-service-credentials-and-relays)) | the operator API, as the roles allow | act beyond the principal's roles | `operator` |
| `service` | an orchestrator, a script, a polling connector container, or a gateway adapter registration | exactly one agent | `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `results.read:agent`, `results.ack`, `artefacts.read` | approve, answer, read audit, assert an end user's identity, register a callback, call `/v1/operator/*` | `external` (default) or `user`; never `operator` |
| `relay` | an integration that fronts people | one or more agents | assert an end user's identity, read request views, relay approvals and answers within an upper bound, submit chat Triggers, receive notification events | act without a mapped identity; exceed its bound; hold operator tokens; choose "always allow" | up to `operator`, and `operator` only for an identity mapped to a principal |
| `internal` | `ingress-gateway`, `delivery-worker`, `broker` | the platform | the internal API of [data-platform.md §4.2](data-platform.md#42-principals-and-credentials) | be issued to a person, a Harness or an orchestrator | n/a |

**Routing credentials are separate from operator authority** (decision 3). n8n holds `service` credentials for routing work. If the same n8n instance also relays Slack approvals, that is a second, `relay` credential with its own bound, and it is the only one that can carry a person's identity. The two are different rows with different rights, rotated and revoked separately.

**Adapter registrations and connectors.** A webhook-style source handled by a gateway adapter ([data-platform.md §3.2](data-platform.md#32-the-ingress-gateway)) is a `service` credential that authenticates by the vendor's signature instead of a bearer secret: `grants.yaml` registers its adapter kind, signing-secret reference, replay window, agent, source and ceiling (default `external`). A polling connector authenticates with an ordinary `service` credential and gets its source credentials from the broker. Neither holds more than `trigger.submit` for its source.

### 1.3 Listeners per audience (FB2-06)

The platform exposes one listener per audience, each with its own network, certificate, rate limits and route set. A credential of a kind that listener does not accept is refused with 401 before routing.

| Listener | Reachable from | Routes | Accepts |
|---|---|---|---|
| `runtime` (the agent API) | `harness-net-<agent>`, that agent's Harness only | `/v1/auth`, `/v1/work`, `/v1/runs`, `/v1/journal`, `/v1/memory`, `/v1/blobs` (runtime grants) | `runtime` tokens |
| `ingress` (the gateway) | `ao-ingress`, the only published port: orchestrators, connectors, webhook senders, relays | `/v1/triggers`, `/v1/blobs` (attachments only), `/v1/results`, `/v1/work/{cid}/cancel`, `/v1/artefacts`, `/v1/result-schema` | `service` (including adapter registrations), `relay` |
| `operator` | `ao-operator`, never published to the world | `/v1/operator/**`, including the operator forms of Trigger submit and Result reads (`ao trigger send`, `ao results`) | `operator`, `relay` |
| `internal` | `ao-internal`: gateway, delivery worker, broker | not an audience for people ([data-platform.md §3.1](data-platform.md#31-three-listeners-three-networks)) | `internal` |

[data-platform.md](data-platform.md) owns how this maps to containers and networks. The Harness opens no inbound port and has no Channel adapter ([data-platform.md §3.3](data-platform.md#33-inbound-channels-leave-the-harness)), so it is not a Trigger path for anyone: Triggers enter through the gateway or the operator listener, where the data service stamps trust ([§2.3](#23-trust-stamping)).

### 1.4 The delivery worker

FB2-06 asks for a named deliverer. The **delivery worker** ([data-platform.md §3.5](data-platform.md#35-the-delivery-worker)) is a separate process with these properties:

* It claims rows from the `deliveries` outbox through the internal API and acknowledges them there; the data service renders each claim from the stored Result or Human-request payload, so the worker holds no template engine, and redaction and erasure apply on a replay. Nothing else in the system opens an outbound connection to an orchestrator or a Slack app.
* It holds **no database credential** and no agent API access. It cannot read Sessions, Memory or Results except what a claim contains.
* It holds callback signing secrets (message-authentication keys) and no provenance key, so a compromise lets an attacker re-send or drop deliveries but not forge an attestation. A header credential a receiver requires is a broker record, not a worker secret.
* Its egress is the broker's: only the destinations of registered callbacks, each under an `outcome_callback` entry of the egress config ([§4.9](#49-destination-safety-and-failure-notification), [trust-and-egress.md §2.7](trust-and-egress.md#27-channel-deliveries-and-outcome-reports)).
* It reports `ao_component_last_seen_age_seconds{component="delivery_worker"}` (operations.md §6.3); the existing alert on absence applies.

---

## 2. Trigger API

### 2.1 Request

```http
POST /v1/triggers HTTP/1.1
Host: ao.example.internal
Authorization: Bearer <service credential>
Content-Type: application/json

{
  "schema": "ao.trigger/1",
  "source": "n8n-factory",
  "correlation_id": "issue-482:code:1",
  "inputs": [
    { "type": "text", "name": "task",
      "text": "Fix the failing checkout test described in the issue. Open no PR; produce a patch." },
    { "type": "text", "name": "issue-body", "text": "…issue text…", "declared_trust": "external" }
  ],
  "priority": "normal",
  "callback": { "id": "n8n-results" },
  "client_context": { "workflow": "factory-main", "n8n_execution": "8812" },
  "ttl": "PT2H"
}
```

### 2.2 Fields

| Field | Required | Meaning |
|---|---|---|
| `schema` | yes | `ao.trigger/1`. Additive changes keep the major; unknown fields are rejected, so a typo is not silently ignored |
| `source` | yes | A Trigger source declared in `agent.yaml` (`triggers.sources`) and permitted to the credential. Per-source dedup, coalescing and rate rules come from there |
| `correlation_id` | no; required with `callback` | 1 to 200 characters of `[A-Za-z0-9._:~-]`, case-sensitive, unique within the agent. No `/`, so it is safe in a path segment |
| `inputs` | yes | 1 to 32 parts, below. Total body at most 256 KiB (*proposal*) |
| `priority` | no | `high`, `normal` (default) or `low`; capped by the credential's `max_priority`. Selects the class offset of execution.md §4.2 |
| `delivery` | no | `queue` (default) or `follow`. `steer` is refused with 422 `steer-not-allowed` for a correlated Trigger (R2); an uncorrelated one follows execution.md §3.2 |
| `session_key` | no | The shared key of a keyed-thread **Session strategy**. Ignored under the default per-work-item strategy |
| `dedup_key` or header `Idempotency-Key` | no; refused with `correlation_id` | A windowed (24 h) duplicate key for uncorrelated Triggers. Sent with a correlation ID it is a 422 `redundant-dedup-key`: the correlation ID *is* the identity |
| `coalesce` | no | `none` (default) or `same_correlation` ([§2.5](#25-correlation-dedup-and-coalescing)). Only meaningful with a correlation ID |
| `declared_trust` | no | `external`, `user` or `operator`. It can only lower the trust the credential would give (R9). It sets the default for parts without their own |
| `declassify` | operator token only | `{attestation_ids[], reason}`: names attestations of `attested_result` parts to ignore when stamping trust ([§6.2](#62-the-rule)). Needs the `declassify` right; the part is stamped `min(declared_trust, operator ceiling)`; audited with the principal. From any other credential kind: 422 `declassify-not-allowed` |
| `lineage_ids` | no | Up to 64 **Lineage IDs** (the `result_id`s and `artefact_id`s of the Results and artefacts this content derives from). Provenance, not trust ([§6.2](#62-the-rule)); the data service records them with the Work item and in the lineage index ([data-platform.md §6.3](data-platform.md#63-lineage-ids)). Parts of type `attested_result` contribute theirs automatically |
| `sender` | relay only | The asserted end user, `{provider, team, user}`. From any other credential kind: 422 `sender-not-allowed` |
| `reply_route` | no | `{callback, ref}`, where `callback` is a registered relay callback and `ref` is at most 1 KiB of opaque routing data. It chooses *where* a question or notification is posted. It never chooses *who may answer* ([§9.4](#94-question-lifecycle-the-addressed-users-view)) |
| `callback` | no | `{id}` of a registered results callback permitted to the credential, or `{id, url}` where the callback is registered with a `url_prefix` and `url` starts with it ([§4.1](#41-callbacks)). Defaults to the credential's `default_callback`. With none, the Result is available by `GET` only |
| `client_context` | no | At most 2 KiB of JSON, echoed in the Result, never shown to the model, never trusted. For the orchestrator's own bookkeeping, not secrets |
| `ttl` | no | ISO 8601 duration for the queue TTL of execution.md §4.4, bounded by the operator's maximum. Expiry produces a Result with status `expired` |

**Parts** (`inputs[]`). Each has an optional `name` and `declared_trust`.

| `type` | Content | Notes |
|---|---|---|
| `text` | `text`, at most 64 KiB | Rendered in a delimited data block with its trust label ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)) |
| `json` | `value`, at most 64 KiB serialised | Same |
| `blob` | `sha256`, `media_type`, `bytes` | Uploaded first with `PUT /v1/blobs/{sha256}` on the ingress listener; at most 10 attachments and 25 MiB per Trigger (*proposal*); the service verifies the hash and an upload is required to gain an ownership row (FB-14) |
| `attested_result` | `attestation` (a compact JWS), the Result `fields` it covers, optional `summary` and artefacts as `blob` parts | Verified by the receiving data service ([§6](#6-trust-across-agents)); any failure is a 422, never a silent downgrade |

### 2.3 Trust stamping

The data service stamps the ingress envelope (immutable) from the authenticated credential, never from request fields:

```
envelope = {
  actor_id, credential_id, credential_kind, source_id, channel_id,
  sender,                       -- a relay's asserted end user, mapped to a principal or null; actor_id is that principal's ID for a mapped sender, else the credential's
  trust_ceiling,                -- the credential's ceiling (lowered further by the sender's mapping)
  declared_trust,               -- the request's value, never above the ceiling
  part_trust[],                 -- per part (§6.2)
  trust_ingress,                -- minimum over the parts: what execution.md's work_items.trust_ingress holds
  read_scopes, write_scopes, default_write_scope,   -- as memory.md MEM-7.1
  correlation_id, callback_id, reply_route, lineage_ids
}
```

`trust_ceiling` is the field Memory already reads (memory.md MEM-7.1); Memory caps Fact trust at it and at the Work item's `trust_ingress`. Nothing here changes what Memory does with it.

### 2.4 Responses

Errors are RFC 9457 problem details with a stable `type`; `Retry-After` is set wherever a retry makes sense.

| Status | Meaning |
|---|---|
| `202 Accepted` | A new Work item was created. Body: `{work_item_id, correlation_id, state: "queued", deduplicated: false, coalesced: false, result_url}`; `Location` is the result URL |
| `200 OK` | A duplicate ([§2.5](#25-correlation-dedup-and-coalescing)). Same body with `deduplicated: true` and the Work item's current state, plus `result_url` when it is terminal |
| `202` with `coalesced: true` | The Trigger joined a queued Work item under `same_correlation` |
| `400`, `401`, `403` | Malformed; unknown or revoked credential; right missing, or `source-not-permitted`, `callback-not-permitted`, `priority-not-permitted` |
| `409 correlation-conflict` | The correlation ID is bound to a Work item with a different fingerprint. The body names its state and result URL |
| `410 correlation-retired` | The correlation ID is bound to a Work item whose data has been purged (R4). The body carries the retained status and `completed_at` |
| `413`, `422` | Too large; validation (`steer-not-allowed`, `sender-not-allowed`, `declassify-not-allowed`, `redundant-dedup-key`, `attestation-invalid`, `attestation-mismatch`, `issuer-not-accepted`, `schema-unknown`) |
| `429`, `503` | Rate or per-source share exceeded; queue or byte cap reached (execution.md §4.4); `session-busy` for a parked thread (execution.md §6.5). **Nothing was accepted and no binding exists**, so retrying with the same correlation ID is safe |

### 2.5 Correlation, dedup and coalescing

Correlation IDs are bound to the credential that created them: another credential gets 403 on the same ID unless it holds `results.read:agent`.

**Fingerprint.** `fp = HMAC-SHA256(agent_key, JCS(source, session_key, priority, delivery, coalesce, [per part: type, name, trust, SHA-256 of canonical content]))` ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) canonical JSON). `callback` and `client_context` are not in it. The key is per agent, so a tombstone leaks nothing about the content.

**Decision table.** Evaluated in the intake transaction, after authentication and before the queue is touched.

| Trigger | Existing state | Result |
|---|---|---|
| Has `correlation_id`, never seen | none | Create the binding and the Work item. `202` |
| Same ID, same fingerprint | any | `200`, the original handle. Holds for the **whole retention of the binding, not the 24 h dedup window**. Beyond Work-item retention: `410 correlation-retired` |
| Same ID, different fingerprint, `coalesce: same_correlation` on both | Work item `queued` and the source's debounce window open, fewer than `max_coalesced` (20) parts merged | Append the parts in arrival order, record the merged fingerprint. `202 coalesced` |
| Same ID, different fingerprint, otherwise | any | `409 correlation-conflict` |
| Same ID, same credential, a different `callback` or `client_context` | Work item not terminal | Replace them (audited `trigger.reattached`), so a restarted workflow can re-attach. Terminal: ignored; use replay ([§4.6](#46-replay-lookup-and-reconciliation)) |
| No `correlation_id`, has `dedup_key` | key seen within 24 h | `200`, original Work item, as before |
| No `correlation_id` | no key match, coalescing window open for the source | Existing coalescing, **among uncorrelated Triggers only** |
| Has `correlation_id` | an uncorrelated or differently correlated Work item exists | Never merged (R2) |

* **Dedup precedes coalescing.** A retried duplicate of a Trigger already coalesced returns `200` naming the Work item it joined; the binding keeps the list of merged fingerprints.
* **No steering.** A correlated Trigger is never merged into a running Run, because the running Run's Result belongs to another correlation ID. Under `delivery: steer` it is refused; otherwise it is its own Work item.
* **Parked threads.** A correlated Trigger queued behind a parked Session head keeps its binding from acceptance, so a duplicate after 24 h of parking is still recognised (this extends execution.md §6.5's rule for dedup keys).
* **Horizon (CX2-06).** The binding outlives everything else. The `correlations` row keeps a keyed hash of the ID, the Work item ID, the status and Outcome type, `completed_at` and the `result_id` after the Work item and Result are purged at 90 days ([§3.7](#37-retention-tombstones-and-erasure)). An expired identity therefore returns `410`, never new work.
* **Cancel.** `POST /v1/work/{correlation_id}/cancel` (right `work.cancel_own`) cancels a queued, running or parked Work item through the controls of execution.md §4.5. If the Work item is already terminal it returns `200` with the existing Result unchanged. A cancel racing completion has exactly one winner, because both are the single terminal transition.
* **Restore.** Bindings are operation identities recorded in the external security ledger ([operations.md](operations.md) R-B5, R-B6). After a restore, a binding the ledger knows but the database lacks yields one synthesised Result (`failed`, reason `lost_in_restore`) at `ao restore --release`, delivered like any other; a resubmission is `409 correlation-conflict`, never new work.

### 2.6 Backpressure and limits

Rate and queue bounds are those of execution.md §4.4 (`Q_cap`, per-source share, byte cap), unchanged. Per credential, a token bucket (*proposal*: capacity 10, which is the burst target, refilling 2 per second) sits in front of the agent-wide `Q_cap`, so one orchestrator cannot take the whole burst allowance. Orchestrators must treat `429` and `503` as "not accepted" and retry with backoff, honouring `Retry-After`, **using the same correlation ID**.

### 2.7 Accepted response

```json
{
  "work_item_id": "wi_9KD2",
  "correlation_id": "issue-482:code:1",
  "state": "queued",
  "deduplicated": false,
  "coalesced": false,
  "result_url": "/v1/results/issue-482:code:1"
}
```

---

## 3. Result

### 3.1 One Result per Work item

Every Work item that reaches a terminal state gets one Result, including those with no correlation ID (internal items, schedule firings, uncorrelated Triggers). Only correlated ones can be looked up by ID and delivered to a callback; the others are visible to operators (`ao results get --work-item`).

| Work-item terminal state | `status` | `outcome.type` | `outcome.reason` |
|---|---|---|---|
| `done` | `succeeded` | `nothing_to_report`, `report` or `alert`, chosen by the agent | none |
| `failed` | `failed` | `failed` | `agent_reported`, `crash_limit`, `wall_clock_budget`, `budget_exhausted`, `result_invalid`, `no_result_submitted`, `operator_abandoned`, `restore_review_expired`, `lost_in_restore` |
| `cancelled` | `cancelled` | `failed` | `cancelled_by_caller`, `cancelled_by_operator` |
| `expired` | `expired` | `failed` | `ttl` |

A **quiet success** (`succeeded` with `nothing_to_report`) is delivered like any other (R3). That removes the first CX2-06 scenario: an orchestrator waiting forever on a Run that had nothing to say.

A Work item that is not yet terminal reports its state, not a Result ([§4.6](#46-replay-lookup-and-reconciliation)). `blocked` is not terminal; to keep R1 and still never leave an orchestrator waiting, a correlated Work item blocked longer than `blocked_result_timeout` (24 h, *proposal*) is moved to `failed` with the reason of the block (`crash_limit`, `restore_review_expired`). An operator who wants another attempt submits a new Trigger with a new correlation ID.

### 3.2 Envelope

`ao.result/1`. Within a major version changes are additive and receivers ignore unknown fields.

```json
{
  "schema": "ao.result/1",
  "result_id": "res_7Q4M",
  "result_seq": 1184,
  "correlation_id": "issue-482:code:1",
  "work_item_id": "wi_9KD2",
  "agent": "coder",
  "status": "succeeded",
  "outcome": { "type": "report", "reason": null },
  "fields_schema": { "id": "coder/3", "sha256": "5e1c…" },
  "fields": {
    "branch": "ao/issue-482",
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
      "expired": false,
      "download": { "url": "https://ao.example.internal/v1/artefacts/art_3WE1?exp=1765793561&cid=cred_5N&sig=…", "expires_at": "2026-12-15T10:27:41Z" }
    }
  ],
  "trust": {
    "level": "external",
    "basis": { "ingress": "external", "exposure": "external", "ceiling": "external" }
  },
  "provenance": {
    "issuer": "ao:agent/coder",
    "kid": "coder-2026-12",
    "run_id": "run_5G1",
    "segments": 2,
    "config_version": "cfg_9c1e",
    "attestation": "eyJhbGciOiJFZDI1NTE5Iiwia2lkIjoiY29kZXItMjAyNi0xMiJ9.eyJ…"
  },
  "timing": {
    "accepted_at": "2026-12-15T09:41:03Z",
    "started_at": "2026-12-15T09:41:09Z",
    "completed_at": "2026-12-15T10:07:41Z"
  },
  "trigger": {
    "count": 1,
    "source": "n8n-factory",
    "client_context": { "workflow": "factory-main", "n8n_execution": "8812" }
  },
  "usage": { "turns": 17, "cost_usd": 0.84, "estimated": false }
}
```

| Field | Meaning |
|---|---|
| `result_id`, `result_seq` | Stable identity; and a position in the agent's gap-free, commit-ordered sequence used for reconciliation ([§4.6](#46-replay-lookup-and-reconciliation)) |
| `status` | `succeeded`, `failed`, `cancelled` or `expired` |
| `outcome` | The glossary's **Outcome** (what a person would be told) and a coded reason for non-success |
| `fields`, `fields_schema` | The typed fields the agent filled, validated against the schema declared in `agent.yaml` ([§3.3](#33-declaring-the-fields)); `null` unless `status` is `succeeded`. The schema ID and hash say which declaration they were produced under |
| `summary` | At most 4 KiB of agent-written prose. **Untrusted text at the level of `trust.level`**: it is for people and logs, never for an orchestrator to execute or interpolate into code |
| `artefacts` | References only ([§5](#5-artefact-export)). `download` is a freshly signed link, regenerated on every read and every delivery attempt |
| `trust.level` | The minimum of the ceiling, the Work item's ingress trust and the **exposure** of the Run at completion (the least-trusted input it ever saw, Memory included; [trust-and-egress.md §1.4](trust-and-egress.md#14-exposure), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). `basis` shows the terms so a receiver can see why. The attestation carries the same level together with `exposure` and `upstream` ([§6.1](#61-attestation)) |
| `provenance.attestation` | A compact JWS over the claims below, signed by the data service ([§6.1](#61-attestation)) |
| `usage` | The settled Budget figure for the Run (operations.md §1); `estimated` is true when settled at a full reservation |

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

* **Closed schema.** `additionalProperties: false` at every object level (checked at deploy); no `$ref` except local `$defs`; at most six levels deep; numbers within the I-JSON range of RFC 8785 (integers up to 2^53 − 1), so the canonical digest in [§6.1](#61-attestation) is well defined. A schema that breaks these rules fails `ao deploy`.
* **Size.** `fields` at most 32 KiB serialised, `summary` at most 4 KiB, at most 20 artefacts (*proposals*), so a delivery body stays under about 64 KiB. [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) recommends payloads under about 20 KB: keep typed fields small and put bulk content in artefacts.
* **Versioning.** `ao deploy` hashes the JCS form of the declaration. A new hash gets the next integer (`coder/4`) and `ao deploy --plan` classifies the change: *additive* (a new optional property, a widened enum) or *breaking* (anything else). A breaking change needs `--accept-breaking-result-change`, and the plan prints which orchestrator workflows to update. A Work item finishes under the declaration it started with (it stores its config version, architecture.md "State"), and a Result always names the schema ID it was produced under.
* **Discovery.** `GET /v1/result-schema` (ingress listener, any credential of the agent) returns the envelope version, the current fields schema with its ID and hash, and the previous versions still in flight. Orchestrator authors generate validation from it.
* **Envelope compatibility.** A callback pins `result_schema: 1`. A future `ao.result/2` is served only to callbacks that opt in, and `/1` stays available for one deprecation window, as for the migration N and N-1 rule in operations.md §2.

An agent with no `result:` block still produces valid Results: `fields` is `{}`, the Outcome and summary come from the Run's existing Outcome mechanism, and `fields_schema.id` is `<agent>/0`.

### 3.4 How the agent fills the fields

A Harness-side tool `submit_result(outcome, fields, summary, artefacts)` (executor class H, execution.md §1.1; effect class `memory`, so no approval by default) does three things:

1. **Validates** the call against the Work item's declared schema and returns errors as a tool error: JSON Pointer paths and messages, with any echoed value cut to 100 characters, so the model can repair within `max_repair_turns`.
2. **Stores** the proposal as a Session entry. The final `complete` operation names that entry; the data service **reads the stored entry** to build the Result and validates it again. The Harness cannot change the fields between validation and completion, and the entry is the evidence.
3. **Marks the Run complete-able.** A Run that ends without a valid submission gets one nudge turn from the loop; then, if `require` is true, it fails with `no_result_submitted`. An invalid final submission fails with `result_invalid`. **No webhook ever carries `fields` that did not validate.**

If the agent reports `outcome: failed`, the Work item is `failed` with reason `agent_reported`, `fields` is `null`, and the explanation is the `summary`.

### 3.5 Data model and the terminal transaction

```text
correlations(correlation_hash PK, work_item_id, result_id NULL, credential_id, fingerprints[],
             status NULL, outcome_type NULL, completed_at NULL, created_at, retired_at NULL)
results(result_id PK, work_item_id UNIQUE, correlation_hash UNIQUE NULL, result_seq UNIQUE,
        schema_ver, fields_schema_id, status, outcome_type, outcome_reason, fields jsonb NULL,
        summary text, trust_level, trust_basis jsonb, artefacts jsonb, attestation text,
        client_context jsonb, usage jsonb, created_at)
deliveries(delivery_id PK, result_id NULL, request_id NULL, callback_id, event_type, state,
           attempt int, next_attempt_at, last_status int NULL, last_error text NULL,
           first_attempt_at, delivered_at NULL, acked_at NULL, ack_disposition NULL,
           replay_of NULL, replayed_by NULL)
callbacks(callback_id PK, kind, config jsonb, secret_ref, state)           -- loaded from grants.yaml at deploy
```

Inside the terminal transition of execution.md §3.2, in the same transaction as the Outcome row and the Session-lock release:

```sql
UPDATE agent_state SET result_seq = result_seq + 1 RETURNING result_seq;     -- serialises; gap-free, commit order
INSERT INTO results (...) VALUES (...);          -- UNIQUE(work_item_id), UNIQUE(correlation_hash): the second INSERT cannot succeed (R1)
UPDATE correlations SET result_id = $r, status = $s, outcome_type = $o, completed_at = now()
 WHERE correlation_hash = $h;
INSERT INTO deliveries (...) SELECT ... FROM bound_callbacks(...);           -- one per results callback; never filtered by policy (R3)
INSERT INTO notification_outbox (...);                                       -- the human Outcome delivery; the policy engine filters only these
```

The attestation is signed inside this transaction by the data service ([§6.1](#61-attestation)); at about 500 Results a day the serialisation on `agent_state` costs nothing. Work-item delivery is at least once (ADR-0007), but a Run resumed after a crash writes this transaction at most once, because the unique constraints reject a second.

### 3.6 Special terminal paths

| Path | Result |
|---|---|
| Quiet success | `succeeded` / `nothing_to_report`, delivered |
| Run crashes, then `crash_limit` | An uncorrelated item fails as in execution.md §5.2. A correlated item lands `blocked(poison_review)` and gets its Result when the operator abandons it or `blocked_result_timeout` passes ([§3.1](#31-one-result-per-work-item)). `ao work retry` is therefore refused on a correlated item that already has a Result (R6); see [§15](#15-amendments-to-other-documents) |
| Queue TTL | `expired` / `ttl`, created by the data service's expiry |
| Cancel | `cancelled`; no `fields` |
| Restore | `lost_in_restore` as in [§2.5](#25-correlation-dedup-and-coalescing); every item blocked for `restore_review` follows `blocked_result_timeout` |
| Maintenance items | Have no Result row (they are `kind='maintenance'`) |

### 3.7 Retention, tombstones and erasure

* **Results and deliveries** follow Work-item retention (90 days, data-store requirements §7). **Tombstones** in `correlations` are permanent and tiny (a keyed hash, a status, two timestamps, an ID): about 180,000 rows a year at 500 a day.
* **Erasure.** `results.fields`, `summary`, `client_context`, artefact blobs, `attached` Trigger parts and the delivery rows' `last_error` are derived copies and are in the deletion cascade (ledger FB-11 and CX-11). The tombstone holds nothing erasable. `deliveries` rows store no payload: a replay re-renders from `results`, so redaction takes effect on replay. Erasure is complete inside the platform, across agents by the lineage cascade ([data-platform.md §6.3](data-platform.md#63-lineage-ids)); each erasure emits `erasure` events ([§4.1](#41-callbacks)).
* **Outside the guarantee:** whatever the orchestrator copied (its execution data, its logs). Receivers learn of an erasure from the `erasure` callback and erase their own copies (CX2-08/FB2-20; [§18](#18-open)).

---

## 4. Delivery protocol

### 4.1 Callbacks

A **callback** is registered by the operator in `grants.yaml` ([§8.3](#83-grantsyaml)), never by a Trigger and never by a service credential, so a compromised or injected submitter cannot send results anywhere new. Each callback's URL must also fall under a destination entry with `role: outcome_callback` in the agent's egress config, so the broker authorises the post ([trust-and-egress.md §2.7](trust-and-egress.md#27-channel-deliveries-and-outcome-reports)); `ao deploy` refuses a callback without one. Three kinds share the transport:

| Kind | Receives | Subject to notification policy |
|---|---|---|
| `results` | `ao.result.final` only | **No** (R3) |
| `relay` | `ao.human_request.opened`, `ao.human_request.resolved`, and operator alerts | Digest and quiet-hours policy apply to informational events only; approval and question events are never digested ([§9.6](#96-notification-inbox-and-reminders)) |
| `erasure` | `ao.erasure.requested`, `ao.erasure.completed`: `{event, erasure_id, at, lineage_ids[], agents_reached[], status}`, no subject and no content ([data-platform.md §6.4](data-platform.md#64-callbacks-and-governed-references)) | **No** |

A `results` callback has either a fixed `url`, or a `url_prefix`: a Trigger may then give `callback: {id, url}` where `url` starts with the prefix, and the prefix must lie inside the `outcome_callback` entry's match. The prefix lets one n8n instance resume a Wait node whose URL is created at run time ([§7.4](#74-pattern-b-a-waiting-execution)) without making the destination free-form. A Trigger-supplied URL is normalised (no userinfo, no `..`, https, same host as the prefix) and treated as a bearer secret: stored, hashed in the audit log, erased with the Work item.

### 4.2 Event envelope and headers

```http
POST /webhook/ao-results HTTP/1.1
Content-Type: application/json
User-Agent: ao-delivery/1
webhook-id: dlv_2H8F
webhook-timestamp: 1765793273
webhook-signature: v1,K5oZfzN95Z9UVu1EsfQmfVNQhnkZ2pj9o9NDN/H/pI4=
ao-event: ao.result.final
ao-idempotency-key: issue-482:code:1
ao-body-signature: sha256=3c1f…            (only when the callback sets compat_body_signature)
```

```json
{
  "schema": "ao.event/1",
  "type": "ao.result.final",
  "delivery": { "delivery_id": "dlv_2H8F", "attempt": 3, "sent_at": "2026-12-15T10:08:41Z", "replay": false },
  "agent": "coder",
  "data": { "…": "the Result envelope of §3.2" }
}
```

* `webhook-id` is the **delivery ID**: constant across the retries of one delivery. `ao-idempotency-key` is the **correlation ID**: constant across every delivery and replay of the Result. This is the idempotency key.
* The body is serialised once per attempt and signed as sent. `attempt`, `sent_at` and the freshly signed artefact links change per attempt; the Result inside is identical, including `result_id` and `attestation`.
* `ao.ping` (a signed no-content event) is sent by `ao callbacks test`.

### 4.3 Signing and verification

**Scheme: Standard Webhooks `v1`** (HMAC-SHA256). The signed content is `webhook-id.webhook-timestamp.body`; the signature is `base64(HMAC-SHA256(key, content))`; the key is the base64-decoded bytes of the callback secret `whsec_…` (24 to 64 random bytes, generated by `ao callbacks create`, shown once). The header carries a space-separated list of signatures, which gives zero-downtime rotation: during a rotation overlap the worker signs with both the new and the old key (see *Rotation* below). This signs the metadata as well as the body, which is why it is the primary scheme rather than a body-only HMAC.

**Compatibility header.** Some receivers verify only a body HMAC with a configured secret (Kestra's Webhook trigger does; n8n's nodes verify nothing of the kind). For them a callback may set `compat_body_signature: true`: the worker adds `ao-body-signature: sha256=<hex>`, the hex HMAC-SHA256 of the raw body under the **ASCII bytes of the secret string exactly as issued** (including `whsec_`), the GitHub-style format that Kestra's `signature` option accepts. Because the body carries `delivery_id`, `attempt` and `sent_at`, a body-only signature still binds them. Whether Kestra HMACs with the string's bytes is **[INFERENCE]**; acceptance test C21 settles it.

**Receiver checklist** (the contract a consumer must meet):

1. Read the **raw body**; do not re-serialise before verifying.
2. Recompute the signature with a constant-time comparison; accept if any signature in the header matches any secret you hold.
3. Reject if `|now − webhook-timestamp|` exceeds 5 minutes (replay window; clocks must be within it).
4. Deduplicate on `correlation_id` (a different `result_id` for a known correlation ID is a bug: alert, do not process).
5. Make the step idempotent; return `2xx` only after the event is durably recorded.
6. Call `POST /v1/results/{cid}/ack` after the *processing* succeeds ([§4.5](#45-acknowledgement)).

**Rotation.** `ao callbacks rotate <id>` creates a second secret; for `overlap` (default 24 h) the worker signs with both; then the old one retires. A receiver that can hold only one secret gets 401s from its own verifier when it switches; the retry schedule ([§4.4](#44-attempts-schedule-and-status-handling)) absorbs this, so nothing is lost, and the operator sees the 401 alert of §4.4.

**Why not a body-only HMAC, or asymmetric signatures, as the primary.** A body-only HMAC does not bind the timestamp or ID unless the body does (we make it, for the compatibility header). Standard Webhooks also offers `v2a` asymmetric signatures; they are the better scheme when the receiver is not as trusted as the sender, but they need receiver library support and a public-key registry. The attestation of §6.1 already uses an asymmetric signature where it matters (provenance); callback authenticity uses the symmetric scheme, which every receiver in §7 can implement. `v2a` stays an option behind the same header.

### 4.4 Attempts, schedule and status handling

*Proposal*, following the shape [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) recommends (exponential backoff with jitter, a schedule spanning days, 15 to 30 s timeouts):

| Attempt | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Delay after the previous | 0 | 5 s | 30 s | 5 min | 30 min | 2 h | 6 h | 12 h | 24 h | 24 h |

Each delay gets ±20% jitter. The window is 72 h from the first attempt (`retry.window`); a `Retry-After` is honoured as a lower bound up to 1 h. Per-attempt timeout 15 s. One delivery is never in flight twice: the next attempt is scheduled only after the previous one's response or timeout, which prevents a receiver racing itself on a slow response (receivers must still be idempotent, because a timed-out attempt may have been processed).

| Response | Treatment |
|---|---|
| `2xx` | Delivered (transport acknowledged) |
| `3xx` | Failure. Redirects are not followed; fix the registered URL |
| `410 Gone` | The receiver no longer wants this callback: the callback is paused, an operator alert is raised, the delivery waits (`paused`) for `ao callbacks resume` |
| `429`, `502`, `503`, `504` | Failure; `Retry-After` honoured; the callback's `max_in_flight` is halved for 10 minutes |
| `401`, `403` | Failure; after 3 consecutive across any results, an operator alert names the callback (secret rotation or a misconfigured verifier is the usual cause) |
| other `4xx`, `5xx`, timeout, connection error | Failure on the schedule |

**Circuit breaker.** After 10 consecutive failed attempts across the callback, the worker pauses the callback for 10 minutes before trying again (protects a recovering receiver). **Exhaustion.** When the window ends, the delivery becomes `exhausted`, an `alert` notification goes to the operators, and the Result stays retrievable by `GET`; it is never discarded or retried silently afterwards.

```mermaid
stateDiagram-v2
    [*] --> pending: terminal transaction
    pending --> in_flight: claim
    in_flight --> delivered: 2xx
    in_flight --> pending: failure, next attempt scheduled
    in_flight --> exhausted: window ended
    in_flight --> paused: 410 or circuit breaker
    paused --> pending: ao callbacks resume
    delivered --> acked: POST /ack (accepted)
    delivered --> pending: require_ack and ack_timeout passed
    delivered --> acked_rejected: POST /ack (rejected)
    delivered --> delivered_unacked: ack redeliveries used up
    exhausted --> pending: ao results replay (a new delivery)
    acked --> [*]
```

### 4.5 Acknowledgement

Two levels, because a `2xx` only means the receiver's HTTP server answered:

1. **Transport acknowledgement** is the `2xx`. It stops the retry schedule.
2. **Processing acknowledgement** is `POST /v1/results/{correlation_id}/ack` with `{"result_id": "…", "disposition": "accepted"}` (or `"rejected"` with a `reason` of at most 200 characters), under `results.ack`. It is idempotent. With `require_ack: true` on the callback (recommended), a delivered Result not acknowledged within `ack_timeout` (15 min) is delivered again (same delivery ID, next attempt number), spaced 15 min, 1 h, 4 h, 12 h, 24 h; after that it is `delivered_unacked` and an operator alert fires. A `rejected` disposition raises an operator alert at once (usually a schema mismatch).

This is what makes the n8n "Respond immediately" shortcut safe: the receiver may answer `200` straight away, and if its workflow then fails before processing, the missing acknowledgement triggers a redelivery instead of a silent loss.

### 4.6 Replay, lookup and reconciliation

```http
GET /v1/results/issue-482:code:1
Authorization: Bearer <service credential>
```

| Response | Meaning |
|---|---|
| `200` | The Result envelope (final), plus `delivery: {state, attempts, delivered_at, acked_at}`. `ETag` is the `result_id`; `If-None-Match` is supported |
| `202` with `Retry-After: 5` | Not yet terminal: `{"schema": "ao.result.pending/1", "state": "queued/running/parked/resumable/blocked/cancelling", "waiting_on": {"kind": "approval/question", "request_id": "hr_8F2K", "expires_at": "…"}, "accepted_at": "…"}`. `waiting_on` carries identifiers and times only, never content. An orchestrator uses it to tell a slow Run from a stuck one |
| `404` | Unknown to this credential. A credential with `results.read:own` cannot probe other submitters' IDs |
| `410 correlation-retired` | Purged; the body keeps status, Outcome type and `completed_at` |

* **List and reconcile.** `GET /v1/results?after=<result_seq>&limit=100` returns Results in commit order (`result_seq` is gap-free). An orchestrator that was down, or lost callbacks, catches up by reading from its last seen sequence. Poll no faster than every 5 s; there is a rate limit of 2 per second per credential.
* **Replay.** `ao results replay <correlation-id> [--callback <id>]` (right `results.replay`) creates a **new delivery** (new `delivery_id`, same `result_id`, `replay: true`, `replayed_by` recorded) of the stored Result to the callback. Bulk: `--state exhausted --since 2026-12-14`. Replay is never automatic. Receivers deduplicate on the correlation ID, so a replay of a handled Result is harmless.
* **Lookup after a lost callback** is the same `GET`; every fact in a callback is available there.

### 4.7 Ordering and concurrency

* **Per correlation ID, one Result, so no ordering problem exists.** Across correlation IDs there is no ordering guarantee; orchestrators that need an order get it from their own workflow (the chain in §7.5 encodes the step in the ID).
* **Relay events** carry a per-request `seq`; `resolved` supersedes `opened`; a receiver that sees them out of order ignores the stale one.
* Per callback, `max_in_flight` (4, *proposal*) deliveries run in parallel, FIFO by `created_at`, with retries interleaved; a slow receiver cannot starve others because limits are per callback.

### 4.8 Late results, timeouts and replacement attempts (CX2-06)

| Scenario | Behaviour |
|---|---|
| The orchestrator's step times out | Nothing happens to the Run. The orchestrator either waits, or calls `cancel` (the Result becomes `cancelled`, or `succeeded` if it completed first: one winner), or starts a replacement under a **new correlation ID** |
| A Result arrives for an ID the orchestrator abandoned | It is delivered once, like any other. The receiver finds no live step for that ID, acknowledges with `rejected` and reason `superseded` (an audited, non-alerting disposition), and drops it |
| The relay posts the same Result twice (redelivery, replay, a retry after a timeout) | Same correlation ID, same `result_id`: the second is a no-op for a receiver that follows §4.3 |
| A retry arrives after the 24 h dedup window | Irrelevant to Results: they are identified by the correlation ID, which never expires (R4). Triggers resubmitted with the same ID return `200` or `410`, never new work |
| An orchestrator is restarted mid-flow | It resubmits the Trigger with the same ID (a duplicate; `client_context` and `callback` are re-attached) or reads `GET`/`list`; no state is lost |

The data service never withdraws or rewrites a delivered Result (R6).

### 4.9 Destination safety and failure notification

* **SSRF.** [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) names webhooks as especially exposed to server-side request forgery. Callback URLs are operator-registered and https only (an `http` upstream is accepted only where the operator declares that host record, and `ao deploy --plan` flags it). The worker does not connect anywhere itself: the **broker** makes the connection, only to a host record the operator declared in the egress config, so a Trigger cannot point a delivery at a new host. The broker resolves the host at connect time and refuses link-local and cloud-metadata addresses always; private and loopback addresses are reachable only because an operator declared the host (an in-cluster n8n is private). It never follows redirects.
* **Failure notification** is not a callback: an exhausted delivery, a paused callback or an unacknowledged Result becomes an `alert` notification to the operator recipients through the relay callbacks (the same path as operations.md's `AoHumanRequestExpiredDeny`).
* **Metrics.** `ao_deliveries_total{callback,event,result}`, `ao_delivery_attempts` (histogram), `ao_delivery_oldest_pending_age_seconds{callback}`, `ao_results_unacked`, `ao_callback_state{callback,state}`. Alert examples: oldest pending delivery older than 15 min; any `exhausted`; a callback paused more than 30 min.

### 4.10 Relation to human notification policy

A terminal transition produces two independent outbox streams ([§3.5](#35-data-model-and-the-terminal-transaction)): `deliveries` (machine; never filtered) and `notification_outbox` (human; filtered by the Channel's delivery policy per Outcome, digests included). The policy engine has no access path to `deliveries`. This is invariant R3 and the answer to the CX2-06 observation that suppression and digests are right for people and wrong for workflows.

---

## 5. Artefact export

An **artefact** is a blob an agent publishes as part of its Result, declared by name in `result.artefacts`.

* **Publishing.** `publish_artefact(path, name, media_type)` is a Harness-side tool (class H). The Harness reads the file from the Run's workspace through the runner's `fs.read`, from a persistent workspace area or the scratch area (a Trigger's attachments are at `/scratch/work/inputs/`, [execution.md §2.5](execution.md#25-scratch-empty-at-start-deleted-after-kept-24-hours)), uploads it to the data service as a content-addressed blob with `purpose=artefact`, and records `{name, sha256, bytes, media_type}` and the area labels it read from. Names not declared in `result.artefacts`, media types outside the declaration, and files over `max_bytes` are refused. The bytes are stored once, so a later change to the workspace does not alter the published artefact.
* **Referencing.** The Result lists `{name, artefact_id, media_type, bytes, sha256, retained_until, expired}` and a `download` link. The `sha256` is also in the attestation ([§6.1](#61-attestation)), so a downstream agent can verify that bytes passed on by an orchestrator are the ones the producer attested.
* **The link is signed, time-limited and not a bearer secret.** `GET /v1/artefacts/{artefact_id}?exp=<unix>&cid=<credential_id>&sig=<base64url HMAC>`. The service rejects the request unless **all** hold: the signature verifies; `exp` has not passed (`link_ttl`, 15 min, *proposal*); the request is authenticated (`Authorization: Bearer`) by the credential whose ID is `cid`; that credential holds `artefacts.read` and may see the Result (own or agent scope). A link leaked in a log, a chat message or a webhook retry log therefore opens nothing for anyone else, and nothing after 15 minutes. A fresh link is signed on every `GET` of the Result and on every delivery attempt. For a webhook, `cid` is the callback's `artefact_credential`.
* **Serving.** Range requests as TD-6 blobs; `ETag: "sha256-<hex>"`; `Content-Disposition: attachment`; `X-Content-Type-Options: nosniff`; media types outside a small allowlist (text, JSON, diff, PDF, PNG, JPEG, zip) are served as `application/octet-stream`.
* **Retention.** `artefact_retention` (30 days, *proposal*, per agent); afterwards the blob is garbage-collected and the reference stays with `expired: true` and the hash. A pin keeps an artefact while a Run still uses it (ledger CX-12). Erasure cascades ([§3.7](#37-retention-tombstones-and-erasure)).
* **Limits.** At most 50 MiB per artefact and 200 MiB per Result (*proposal*), counted against the per-agent blob quota of operations.md R-G3.
* **Artefacts are agent output.** They carry the Result's trust. An orchestrator that moves one into another agent does so as a `blob` part next to the attested Result ([§6.2](#62-the-rule)), never by giving agent B a URL: runners and Harnesses have no route to another agent's data service.

The export path is **pull by the orchestrator under its own grant**; no agent ever reads another agent's storage.

---

## 6. Trust across agents

### 6.1 Attestation

Every Result carries `provenance.attestation`, a compact JWS ([RFC 7515](https://www.rfc-editor.org/rfc/rfc7515)) signed by the data service with the agent's Ed25519 **provenance key**, header `{"alg": "Ed25519", "kid": "<agent>-<yyyy>-<mm>"}`. The JOSE `alg` is `Ed25519`, the fully-specified identifier that [RFC 9864](https://www.rfc-editor.org/rfc/rfc9864) registers in place of the polymorphic `EdDSA` of [RFC 8037](https://www.rfc-editor.org/rfc/rfc8037). Some JOSE libraries may still recognise only `EdDSA` **[INFERENCE]**; `ao results verify` is the reference check. Trust decisions rest only on the receiving data service's own verification ([§6.2](#62-the-rule)); the orchestrator never needs to verify anything.

Claims:

```json
{
  "iss": "ao:agent/coder", "agent": "coder", "ver": 1,
  "result_id": "res_7Q4M", "correlation_id": "issue-482:code:1",
  "work_item_id": "wi_9KD2", "run_id": "run_5G1",
  "status": "succeeded", "trust": "external",
  "exposure": { "level": "external", "sources": [{ "kind": "trigger_part", "ref": "issue-body" }], "more": 0 },
  "upstream": [],
  "fields_schema": "coder/3",
  "fields_sha256": "<hex SHA-256 of JCS(fields)>",
  "summary_sha256": "<hex SHA-256 of the UTF-8 summary>",
  "artefacts": [{ "name": "change.patch", "sha256": "8c0a…", "bytes": 18233 }],
  "iat": 1765793261
}
```

* The key is held by the data service. The Harness never has it (R10), so a prompt-injected agent cannot mint an attestation claiming a higher trust than it earned. `trust` is computed server-side from the Run's exposure ([§3.2](#32-envelope), [trust-and-egress.md §4.4](trust-and-egress.md#44-the-attestation)). `exposure` is `{level, sources (at most 6), more}` and `upstream` lists at most 4 attestations (`result_id`, `agent`, `trust`) that fed the Run's input, so the depth of a chain is visible; with the digests an attestation stays under 2 KiB.
* **Key lifecycle.** Custody, the 90-day rotation and the `attestation_key_grace` window are owned by [trust-and-egress.md §4.5](trust-and-egress.md#45-key-management-in-the-data-platform); the secret-inventory row is in operations.md §3.7. The key is generated by `ao deploy` per agent and rotated by `ao secret rotate --provenance` (a new `kid`; old public keys stay verifiable). Public keys are listed at `GET /v1/.well-known/ao-keys` (a JWK set with `kty: OKP`, `crv: Ed25519`) and are known to the other agents' intake inside the same data service.
* **Digests** are over canonical JSON ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785)), so an orchestrator that parses and re-serialises `fields` does not break verification.

### 6.2 The rule

A Work item's trust is stamped at ingress and can only be lowered:

```
part_trust(p) = min( credential.trust_ceiling,
                     p.declared_trust  ?? trigger.declared_trust  ?? credential.trust_ceiling,
                     sender_cap,                         -- relay: the mapped principal's level (operator if it holds trigger.submit on the agent, else user); unmapped identity: user
                     attested_trust(p) if p is attested )
trust_ingress = min over parts of part_trust(p)
```

For an `attested_result` part the receiving data service verifies, in order, and fails the whole Trigger with 422 on any miss (no silent downgrade): the JWS signature and `kid` against the issuing agent's published keys; that the issuer agent is in the receiving agent's `accept_attestations_from` ([§8.3](#83-grantsyaml)) (else `issuer-not-accepted`); that `SHA-256(JCS(fields))`, the summary hash and each artefact's `sha256` (matched to a `blob` part) equal the claims (else `attestation-mismatch`); and that the claims name a `status` of `succeeded` (a failed or cancelled Result is not a useful input and is refused).

* **Orchestrators default to `external`** (decision 3). With the default, everything an orchestrator submits is `external` whatever it is, and every Run it starts is an `external` Run. That does not block the work: trust gates sinks, not Runs ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). Every credentialed effect of such a Run, as of any Run, asks a person unless an operator has listed it in the destination's `auto_effects` ([trust-and-egress.md §2.5](trust-and-egress.md#25-the-decision-table)).
* **Raising a ceiling is an explicit, audited operator act** per credential in `grants.yaml`, never above `user` for a `service` credential ([§1.2](#12-credential-kinds)). It states that the orchestrator's workflow is trusted to pass only content that deserves it.
* **Laundering.** An attestation binds content digests. An orchestrator that changes attested content gets a 422. One that **strips the attestation and sends the text as an unattested part** gets the credential's ceiling for that part, which is `external` by default. That is the residual risk of raising a ceiling above `external` for a credential that forwards agent output; the mitigation is not to raise it, or to raise it only for a credential whose workflows never forward agent output (a human-facing intake, for example). `ao deploy --plan` prints every ceiling above `external` and every attestation acceptance in a "trust surface" list.
* **Receiver takes the minimum.** B's Run starts with `trust_ingress` as above; Memory and the sink policy use it exactly as for any Work item ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).
* **Declassification** is the only way to raise trust above the minimum: an operator-token Trigger with `declassify` ([§2.2](#22-fields)) ignores the named attestations. It is audited with the principal, and no `service` credential or relay can do it ([trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping-and-the-minimum-rule)).
* **Worked examples.**

| Case | Parts | Ceiling | Result |
|---|---|---|---|
| Default n8n, forwards coder's attested Result | attested external | external | `external` |
| n8n raised to `user`, forwards attested `external` Result | attested external | user | `external` (attestation lowers it) |
| n8n raised to `user`, forwards the same text unattested | unattested | user | `user` (laundered; the documented residual) |
| Slack relay, message from an identity mapped to an operator principal, ceiling `operator` | text | operator | `operator` |
| Slack relay, message from an unmapped identity | text | operator | `user` |
| `ao trigger send` by an operator token | text | operator | `operator` |

---

## 7. Orchestrator integration: n8n and Kestra

The orchestrator is an ordinary client of §2 to §5. The template provides no messaging between agents, no workflow engine and no n8n- or Kestra-specific code; this section shows how to meet the contract with them and what was verified.

### 7.1 What was verified

All from the vendors' documentation; links in [§16](#16-external-facts-relied-on).

| Capability | n8n | Kestra |
|---|---|---|
| Receive a webhook | Webhook node: methods incl. POST; auth **Basic, Header, JWT** or n8n user OAuth2; **Raw Body** option; IP allowlist; "Respond" immediately, when the last node finishes, or from a **Respond to Webhook** node; default payload cap 16 MB | Webhook trigger: GET, POST, PUT; URL carries a secret `key`; `fetchType` FETCH, STORE or NONE; optional `wait: true` with `returnOutputs`; no execution is created if a `when` filter or signature check fails |
| Verify a signature | No built-in HMAC verification of incoming webhooks in the documented auth methods **[INFERENCE from the documented list]**; the **Crypto** node has an **Hmac** action (SHA-256 and others, hex or base64) | `signature:` on the trigger: HMAC-SHA1, -SHA256 or -SHA512 over the **raw body**, header name and optional prefix configurable, hex digest only, `401` and no execution on mismatch (v2.0.10 or later). Docs warn a valid signature does not stop a replay |
| Wait for a callback | **Wait** node, "On Webhook Call": the URL is available as `$execution.resumeUrl`, unique per execution; several Wait nodes in one workflow are resumed one after another as that URL is called; auth Basic, Header, JWT or none; method selectable; optional **Limit Wait Time**; IP allowlist | **Pause** task: stays `PAUSED` until resumed from the UI, by `POST /api/v1/{tenant}/executions/{executionId}/actions/resume`, or automatically after `pauseDuration`; survives restarts; can declare `inputs` collected at resume; records who resumed in `outputs.<task>.resumed.by`. The **Resume** task (`io.kestra.plugin.kestra.executions.Resume`) resumes an execution by ID with optional inputs |
| Correlation | n/a | `system.correlationId` is set at execution creation, **Enterprise and Cloud only**; for webhook flows a custom label is the documented workaround, and its duplicate check "is not atomic" |

Consequences for the design:

* **Two waits can be confused in n8n.** The docs say one resume URL resumes Wait nodes sequentially, so a duplicate callback reaches a later Wait. This is CX2-06's n8n scenario; the correlation-ID dedup of §4.3 step 4, done *before* anything resumes, is the defence.
* **Resumption records the resumer, which is the orchestrator.** Kestra's `resumed.by` is a Kestra user or service account. Orchestrator pause or wait is therefore fine for waiting on a *Result* and wrong for approving an *agent effect* (FB2-15 scenario 1). Effect approvals are always **Human requests** answered through §9.
* **Kestra's duplicate guard is not atomic**, and the vendor's advice is to enforce uniqueness where the execution is triggered. Our worker never has two attempts of one delivery in flight ([§4.4](#44-attempts-schedule-and-status-handling)) and gives each delivery a stable ID, which is that "uniqueness at the trigger".
* **Untrusted values must not become code.** Kestra's docs show that interpolating `trigger.body` fields into a shell `commands` list executes them and say to pass values via `env`. A Result's `summary` and any string field are agent-written: the same rule applies in both products. Never template them into scripts, expressions that execute, or the instruction of another model without the attestation path of §6.

### 7.2 What the orchestrator must do (the contract)

| # | Obligation |
|---|---|
| O1 | Choose a correlation ID per logical operation, deterministic in the business key and the step (`issue-482:review:2`). Retry with the same ID; use a new ID for a deliberate re-run |
| O2 | Treat `429`, `503` and network errors on submit as "not accepted" and retry with backoff, honouring `Retry-After` |
| O3 | Verify signature and timestamp on every callback; answer `2xx` only after durable recording; deduplicate on the correlation ID |
| O4 | Acknowledge after processing; send `rejected` if it cannot process the schema |
| O5 | Reconcile on start-up and on a schedule with `GET /v1/results?after=` |
| O6 | Never treat a missing callback as failure: `GET` before giving up, and use `cancel` before replacing |
| O7 | Forward agent output between agents as `attested_result` parts, never as plain text, unless its credential's ceiling was deliberately raised |

### 7.3 Pattern A: an event-driven router (recommended)

One small workflow **submits**; one **results router** receives every Result and decides the next step. No execution waits, so nothing holds a resume URL, nothing times out, and the router restarts safely. State lives in the correlation ID.

```mermaid
sequenceDiagram
    participant T as n8n submit workflows
    participant A as agent data service
    participant W as delivery worker
    participant R as n8n: results router
    T->>A: POST /v1/triggers (correlation_id C)
    A-->>T: 202
    Note over A: Run executes (may park for approval, see §9)
    A->>A: terminal transaction: Result + delivery row
    W->>R: POST callback (signed, delivery D)
    R->>R: verify signature and timestamp, dedup on C
    R-->>W: 200 (after durable record)
    R->>A: next step: POST /v1/triggers (correlation C')
    R->>A: POST /v1/results/C/ack
```

### 7.4 Pattern B: a waiting execution

For a linear workflow that is easier to read as one execution.

* **n8n.** The submit step sends `callback: {id: "n8n-wait", url: "<$execution.resumeUrl>"}`; the callback `n8n-wait` is registered with `url_prefix` set to the instance's resume-URL prefix and `allow_private: true`. The Wait node is "On Webhook Call" with **Header Auth** (a secret header the callback adds via `headers_from_secret`), a **Limit Wait Time**, and a following Crypto/IF pair that verifies the signature before the workflow continues. The shape of the resume URL is not specified in the node documentation, so the operator registers the prefix from a real `$execution.resumeUrl` rather than from this document **[INFERENCE]**. Store the URL as a secret: anyone with it can resume the execution unless the node requires a header.
* **Kestra.** A Pause task waits with `pauseDuration`. A second flow (the results router) has the signed Webhook trigger; on each Result it runs the **Resume** task for the execution named in `client_context`. The resumed flow then reads the Result with `GET /v1/results/{cid}`, so the callback is a doorbell and the `GET` is the truth. A restarted flow that resubmits the same correlation ID re-attaches its new `client_context` ([§2.5](#25-correlation-dedup-and-coalescing)). The API route and Resume task are in the Kestra docs; their authentication is the Kestra instance's own, outside this design.

### 7.5 Worked example: coding → review → security (n8n, Pattern A)

Three agents, each with its own `service` credential, all bound to the one results callback `n8n-results`. Each declares typed fields:

| Agent | `fields` | Artefacts |
|---|---|---|
| `coder` | `branch`, `files_changed`, `tests{passed,failed,skipped}`, `risk` (low, medium, high), `needs_human` | `change.patch` |
| `reviewer` | `verdict` (`approve`, `changes_requested`), `blocking[]` (file, line, message), `nits` (integer) | `review.md` |
| `security` | `verdict` (`pass`, `fail`, `needs_human`), `max_severity` (none, low, medium, high, critical), `findings[]` (id, severity, file, summary) | `report.sarif` |

**Workflows.**

| Workflow | Nodes | Purpose |
|---|---|---|
| `ao-submit-code` | GitHub Trigger (issue labelled `ao:build`) → Set (`cid = issue-{n}:code:1`) → HTTP Request `POST /v1/triggers` on the `coder` credential (Header Auth; retry on failure honouring `Retry-After`) | Starts the chain |
| `ao-results` | Webhook (POST `ao-results`; Header Auth; **Raw Body** on; Respond: *Using Respond to Webhook*) → Crypto Hmac over the raw body (hex) → IF signature equals `ao-body-signature` and `sent_at` within 5 min → dedup store (insert if absent, key = `correlation_id`) → Respond to Webhook `200` → Switch → next-step nodes → HTTP Request `POST /ack` | The router |

The dedup store is any store with an atomic insert-if-absent (n8n's own data store, Redis, a database node). Verifying before answering means a bad signature gets a `401` instead of a silent `200`.

**Router decisions** (Switch on `data.agent`, `data.status` and the step in `correlation_id`):

| Arrives | Condition | Next |
|---|---|---|
| `coder`, step `code:N` | `status = succeeded` and `fields.tests.failed = 0` | Download `change.patch` (HTTP Request, Header Auth, response as file) → `PUT /v1/blobs/{sha256}` on `reviewer` → `POST /v1/triggers` to `reviewer` with `issue-{n}:review:N` |
| `coder` | `succeeded` and `tests.failed > 0`, or `status != succeeded` | Comment on the issue; stop. No agent output is interpolated into the comment except as quoted data |
| `reviewer`, `review:N` | `verdict = changes_requested` and `N < 3` | `POST` to `coder` with `issue-{n}:code:{N+1}`, input: the reviewer's attested Result |
| `reviewer` | `verdict = changes_requested` and `N ≥ 3` | Notify humans; stop |
| `reviewer` | `verdict = approve` | Upload the patch to `security`; `POST` to `security` with `issue-{n}:sec:1`, inputs: coder's and reviewer's attested Results and the patch blob |
| `security` | `pass` and `trust.level` is `user` or `operator` | Open the PR with n8n's own credential (n8n's action, not an agent effect) |
| `security` | `pass` and `trust.level = external` | Open a draft PR and ask a human to merge: an external-trust verdict is not enough to merge automatically |
| `security` | `fail` | Comment findings on the issue |
| `security` | `needs_human` | Post to the security channel; a person decides |

Every branch ends with `POST /v1/results/{cid}/ack`. The loop counter is the number in the correlation ID, so the router is stateless.

**First Trigger (`coder`):** as in [§2.1](#21-request). **Handoff Trigger (`reviewer`):**

```json
{
  "schema": "ao.trigger/1",
  "source": "n8n-factory",
  "correlation_id": "issue-482:review:1",
  "inputs": [
    { "type": "text", "name": "task", "text": "Review the attached change for correctness and style. Report blocking problems only." },
    { "type": "attested_result", "name": "coder-result",
      "attestation": "eyJhbGciOiJFZDI1NTE5Iiwia2lkIjoiY29kZXItMjAyNi0xMiJ9.eyJ…",
      "fields": { "branch": "ao/issue-482", "files_changed": 3, "tests": { "passed": 128, "failed": 0, "skipped": 2 }, "risk": "low", "needs_human": false },
      "summary": "Fixed the rounding error in checkout totals; added a regression test." },
    { "type": "blob", "name": "change.patch", "sha256": "8c0a…", "media_type": "text/x-diff", "bytes": 18233 }
  ],
  "callback": { "id": "n8n-results" },
  "client_context": { "chain": "issue-482" }
}
```

The `blob` part matches the artefact digest in the attestation, so `reviewer` records the patch as produced by `coder`. With the default `external` ceiling the Work item is `external`.

### 7.6 The same chain in Kestra

```yaml
id: ao_results
namespace: factory
tasks:
  - id: wake_waiting_flow
    type: io.kestra.plugin.kestra.executions.Resume
    executionId: "{{ trigger.body.data.client_context.kestra_execution }}"
    kestraUrl: http://kestra:8080
    auth:
      username: "{{ secret('KESTRA_USER') }}"
      password: "{{ secret('KESTRA_PASSWORD') }}"
triggers:
  - id: ao_callback
    type: io.kestra.plugin.core.trigger.Webhook
    key: "{{ secret('AO_RESULTS_WEBHOOK_KEY') }}"
    signature:
      header: ao-body-signature
      algorithm: HMAC_SHA256
      secret: "{{ secret('AO_CALLBACK_SECRET') }}"
      prefix: "sha256="
---
id: code_review_security
namespace: factory
inputs:
  - id: issue
    type: INT
  - id: text
    type: STRING
tasks:
  - id: submit_code
    type: io.kestra.plugin.core.http.Request
    uri: https://ao.example.internal/v1/triggers
    method: POST
    contentType: application/json
    headers:
      Authorization: "Bearer {{ secret('AO_CODER_TOKEN') }}"
    body: |
      {"schema": "ao.trigger/1", "source": "kestra-factory",
       "correlation_id": "issue-{{ inputs.issue }}:code:1",
       "inputs": [{"type": "text", "name": "issue", "declared_trust": "external", "text": {{ inputs.text | toJson }}}],
       "callback": {"id": "kestra-results"},
       "client_context": {"kestra_execution": "{{ execution.id }}"}}
  - id: wait_for_coder
    type: io.kestra.plugin.core.flow.Pause
    pauseDuration: PT2H
  - id: read_coder_result
    type: io.kestra.plugin.core.http.Request
    uri: "https://ao.example.internal/v1/results/issue-{{ inputs.issue }}:code:1"
    headers:
      Authorization: "Bearer {{ secret('AO_CODER_TOKEN') }}"
  # review and security repeat the submit, Pause and read steps with their own credentials,
  # sending the previous Result's attestation, fields and artefact in the parts of §7.5.
```

The two flows are illustrative; the property names were checked against the pages in §16, but the flows were not executed. What happens at the end of `pauseDuration` is the Pause task's `behavior` setting.

### 7.7 What the orchestrator must not do

* Hold an agent's operator token, or use one credential for several agents or both roles.
* Approve or answer for a person using its own service credential (the endpoint refuses it).
* Put secrets in `client_context`, `correlation_id` or `callback.url` outside a `url_prefix` callback (they are stored, echoed and logged).
* Fetch artefacts with an unsigned or expired link, or pass a link to another agent.
* Use orchestrator-side approvals to gate an agent effect. They are fine for workflow decisions (whether to merge), and they are outside this system's audit.

---

## 8. Operators, service credentials and relays

### 8.1 Principals and tokens

A **principal** is a person known to the operator API by a short name (`alice`), declared in `grants.yaml`. A principal holds one or more **tokens**; each token is a credential row of kind `operator` with its own ID, name, creation and expiry time, and last-use time ([operations.md §3.6](operations.md)).

* `ao operator token create --principal alice --name alice-laptop` (right `tokens.manage`, or `tokens.own` for oneself) prints the token once. Default lifetime 90 days, at most 365 (*proposal*). `ao operator token revoke <id>` takes effect on the next request and is written to the external ledger first.
* **Bootstrap.** `ao deploy --bootstrap-principal alice` creates the first token at deployment time; every later change of roles is a change to `grants.yaml`.
* **Roles are changed only by deploying the file.** No API edits a principal's roles, so a stolen token cannot grant itself rights.
* **SSO later.** The operator API will accept an OIDC access token validated against an issuer's published keys and map `iss` plus `sub` to a principal through `idp: {issuer, subject}` on the principal. Only token resolution changes (`resolve(token) → principal, credential, kind`); roles, audit and everything below do not. Not designed further here.
* **Self-approval.** An operator may approve a request raised by work they submitted; the audit records both. A per-effect-class `forbid_self_approval` setting exists for stricter deployments (default off).

### 8.2 Rights and roles

Rights are closed names. Parameterised rights restrict by effect class and tool; there is no wildcard that silently grants more than listed.

| Right | Meaning |
|---|---|
| `work.read`, `results.read`, `requests.read` | See Work items, Results, and the data-service-rendered view of requests |
| `requests.approve` | Decide an `approval` request. Parameters: `effect_classes` (empty by default: none), `tools`, `direct_only` (classes that may not be approved through a relay), `always_allow` (classes for which the approver may choose "always allow" instead of "allow once"; empty by default, never a class in `egress.always_allow_forbidden`, never through a relay; [trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)) |
| `requests.answer_any` | Answer a `question` addressed to someone else (the answer is still `user` trust at most) |
| `work.cancel`, `work.unblock`, `work.abandon`, `parked.expire` | Controls of execution.md §4.5, §6.7 |
| `trigger.submit` | Submit a Trigger as an operator (stamped `operator` trust) |
| `declassify` | Submit an operator Trigger that names attestations to ignore ([§2.2](#22-fields), [trust-and-egress.md §4.3](trust-and-egress.md#43-intake-stamping-and-the-minimum-rule)). Memory declassification is `memory.review` (memory.md MEM-7.6) |
| `results.replay`, `callbacks.manage` | Replay deliveries; test, pause, resume, rotate callbacks |
| `tokens.own`, `tokens.manage` | Create and revoke one's own tokens; any principal's |
| `audit.read` | Read the audit log |
| `memory.review`, `secrets.manage`, `budget.manage`, `data.erase`, `platform.*`, … | Defined by memory.md, operations.md §3 and §1 and data-platform.md §4.2; they attach to roles here |

Built-in roles (custom roles may be added in `grants.yaml`):

| Role | Rights |
|---|---|
| `viewer` | `work.read`, `results.read`, `requests.read`, `tokens.own` |
| `controller` | `viewer` plus `work.cancel`, `work.unblock`, `work.abandon`, `parked.expire`, `results.replay`, `callbacks.manage`, `trigger.submit` |
| `approver` | `viewer` plus `requests.answer_any`; `requests.approve` only for the effect classes named when the role is defined or assigned |
| `auditor` | `viewer` plus `audit.read` |
| `admin` | `controller`, `tokens.manage`, `secrets.manage`, `budget.manage` (no `requests.approve` by default) |
| `platform_admin` | The platform rights of [data-platform.md §4.2](data-platform.md#42-principals-and-credentials) (`platform.backup`, `platform.restore`, `platform.export`, `platform.recovery_open`, `platform.quotas`, `platform.retire`, `credentials.issue`) and `data.erase`; no `requests.approve`; assigned to a principal for the platform, not for an agent |

`service` credentials draw from a different, closed list ([§1.2](#12-credential-kinds)): `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `results.read:agent`, `results.ack`, `artefacts.read`. It contains nothing that approves or answers.

### 8.3 `grants.yaml`

One operator-owned file, mounted where only the operator tooling and the data service can read it (M-1 of technical-decisions.md). The runtime half (what each Harness may reach: Sessions, Memory scopes, blob areas) is owned by [data-platform.md](data-platform.md) and lives under the reserved key `runtime:`. The sections below are this document's.

```yaml
version: 1

runtime: { }                      # per-agent runtime grants: see data-platform.md

roles:                            # custom roles, in addition to the built-ins
  approver-external:
    extends: approver
    rights:
      - requests.approve: { effect_classes: [workspace, external], tools: ["*"], direct_only: [], always_allow: [external] }
  approver-destructive:
    extends: approver
    rights:
      - requests.approve: { effect_classes: [destructive], tools: ["*"], direct_only: [destructive], always_allow: [] }

principals:
  alice:
    display: Alice Example
    agents:
      coder:    [controller, approver-external, approver-destructive]
      reviewer: [viewer]
      security: [controller, approver-external]
    platform: [platform_admin]
    # idp: { issuer: https://login.example.com, subject: "00u1abc" }       # SSO later; unused now
  bob:
    agents:
      coder:    [approver-external]
      security: [viewer]
  carol:
    agents: { coder: [auditor], reviewer: [auditor], security: [auditor] }

credentials:
  n8n-coder:                      # one per agent: a service credential is bound to one agent
    kind: service
    agent: coder
    rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", results.ack, artefacts.read]
    sources: [n8n-factory]
    trust_ceiling: external       # service: external or user, never operator
    max_priority: normal
    rate: { burst: 10, per_second: 2 }
    callbacks: [n8n-results]
    default_callback: n8n-results
    source_cidrs: [10.20.0.0/24]
  n8n-reviewer: { kind: service, agent: reviewer, sources: [n8n-factory], callbacks: [n8n-results], default_callback: n8n-results,
                  rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", results.ack, artefacts.read],
                  trust_ceiling: external, max_priority: normal }
  n8n-security: { kind: service, agent: security, sources: [n8n-factory], callbacks: [n8n-results], default_callback: n8n-results,
                  rights: [trigger.submit, blobs.upload, work.cancel_own, "results.read:own", results.ack, artefacts.read],
                  trust_ceiling: external, max_priority: normal }
  github-factory:                 # a gateway adapter registration: authenticated by the vendor's signature, not a bearer secret
    kind: service
    adapter: github               # built-in adapters: webhook (generic signed), github, slack
    agent: coder
    secret_ref: ao_gh_webhook     # the signing secret, held by the platform
    replay_window: 5m
    sources: [github]
    trust_ceiling: external

  slack-ao:                       # a relay: the only kind that carries a person's identity
    kind: relay
    agents: [coder, reviewer, security]
    provider: slack
    workspace: T01ABC             # the Slack team ID a request must come from
    evidence: assertion           # assertion | slack_signature (§9.3)
    rights:
      assert_identity: true
      read_views: true
      approve: { effect_classes: [workspace, external], direct_only: [destructive] }    # upper bound; allow once only, a relay never carries "always allow"
      answer: true
      trigger.submit: true
    sources: [slack]
    trust_ceiling: operator       # operator only for identities mapped to a principal
    identities:                   # Slack user ID -> principal; null = known, no principal
      U01ALICE: alice
      U02BOB: bob
      U03CARL: null
    rate: { approvals_per_hour: 30, answers_per_hour: 120 }
    callbacks: [slack-notify]

callbacks:
  n8n-results:
    kind: results
    agents: [coder, reviewer, security]
    url: https://n8n.internal.example/webhook/ao-results
    # the URL falls under the agent's `role: outcome_callback` destination in egress.yaml; an in-cluster n8n is a private host the operator declared there
    secret: { file: /run/secrets/ao_cb_n8n_results }       # whsec_… from `ao callbacks create`
    compat_body_signature: false
    header_credential: n8n-callback    # a broker record in egress.yaml (Header Auth on the n8n node); the delivery worker never holds it
    artefact_credential: { coder: n8n-coder, reviewer: n8n-reviewer, security: n8n-security }
    result_schema: 1
    timeout: 15s
    retry: { window: 72h }
    require_ack: true
    ack_timeout: 15m
    max_in_flight: 4
  n8n-wait:                       # pattern B (§7.4): the Trigger supplies the rest of the URL
    kind: results
    agents: [coder]
    url_prefix: https://n8n.internal.example/webhook-waiting/        # set from a real $execution.resumeUrl
    # covered by the same outcome_callback destination (its path_prefix contains the url_prefix)
    secret: { file: /run/secrets/ao_cb_n8n_wait }
  slack-notify:
    kind: relay
    agents: [coder, reviewer, security]
    url: https://relay.internal.example/ao/events
    events: [human_request.opened, human_request.resolved, alert]
    secret: { file: /run/secrets/ao_cb_slack }
  erasure-sink:                   # erasure events: no subject, no content (data-platform.md §6.4)
    kind: erasure
    agents: [coder, reviewer, security]
    url: https://n8n.internal.example/webhook/ao-erasure
    events: [erasure.requested, erasure.completed]
    secret: { file: /run/secrets/ao_cb_erasure }

agent_ingress:                    # per receiving agent: whose attestations it accepts (§6.2)
  coder:    { accept_attestations_from: [reviewer, security] }
  reviewer: { accept_attestations_from: [coder] }
  security: { accept_attestations_from: [coder, reviewer] }
```

### 8.4 Validation (`ao deploy`, `ao grants check`)

| # | Rule |
|---|---|
| V1 | A `service` credential's rights are a subset of the closed list of §1.2; it has no `requests.*`, no operator right; its ceiling is `external` or `user` |
| V2 | A `relay`'s identities map to principals that exist, or `null`; `approve.direct_only` lists real Effect classes; a ceiling of `operator` is allowed but applies only to mapped identities |
| V3 | Every callback is `https` (or an `http` upstream the operator declared in the egress config); its URL falls under an `outcome_callback` destination entry of every agent it lists ([trust-and-egress.md §2.7](trust-and-egress.md#27-channel-deliveries-and-outcome-reports)); exactly one of `url` and `url_prefix`; callbacks are registered here by operators, never through a `service` credential |
| V4 | A credential's `callbacks` all list the credential's agent; `default_callback` is among them; `artefact_credential` names a credential of that agent with `artefacts.read` |
| V5 | Principals, roles and agents exist; `requests.approve` has a non-empty `effect_classes`; `tools: ["*"]` is accepted only inside a named class |
| V6 | Secrets named by `secret` exist; `header_credential` names a broker record in the egress config; no two credentials or callbacks share a secret |
| V7 | `ao deploy --plan` warns when an Effect class that an agent's policy gates (`ask` or `always`) has **no** approver reachable, directly or through a relay (requests of that class could only expire) |
| V8 | If an agent's `questions.when_no_addressee` is `route_operators`, at least one principal for it holds `requests.answer_any` |
| V9 | `accept_attestations_from` names existing agents |
| V10 | The plan prints the **trust surface**: ceilings above `external`, attestation acceptances, relays with `operator` ceilings, every `direct_only` class |
| V11 | The deploy records the file's hash and the diff in the audit log (`grants.deployed`) |
| V12 | An adapter registration names a built-in adapter kind and an existing signing-secret reference; its ceiling is `external` or `user` |
| V13 | `always_allow` lists no class in `egress.always_allow_forbidden`; no `relay` has `always_allow` anywhere in its bound |

### 8.5 The authorisation function

For any operator-listener call: resolve the credential from the token (reject revoked or expired: operations.md §3.6), resolve the **person**, resolve the **agent**, then check the right.

```text
actor(call):
  if token.kind == operator:            person = token.principal;  via = none
  elif token.kind == relay:
        require call carries on_behalf_of {provider, team, user}
        require provider/team == relay.provider/workspace
        principal = relay.identities[user]          # may be null
        person = principal (may be none);  via = relay
  else: refuse (service and runtime tokens never reach the operator listener)

may_approve(request, actor, decision):
  request.kind == approval AND request.state == open
  AND actor.person exists                                          # R7: no person, no approval
  AND person holds requests.approve for request.agent with
        request.effect_class in effect_classes AND request.tool matches tools
  AND if actor.via == relay:
        relay.rights.approve allows request.effect_class
        AND request.effect_class not in relay.rights.approve.direct_only
        AND not in the person's direct_only
        AND relay rate limit not exceeded
        AND decision in {allow_once, deny}                         # a relay can never choose allow_always
  AND if decision == allow_always:
        actor.via == none
        AND request.effect_class in the person's always_allow
        AND request.effect_class not in egress.always_allow_forbidden
        AND the credential account is verified (not verify: none)  # trust-and-egress.md §3.9
  AND body.args_hash == request.args_hash AND body.view_digest == request.view_digest   # the view includes the entry an always_allow would add

may_answer(request, actor):
  request.kind == question AND request.state == open
  AND ( actor matches request.addressee           # same principal, or same relay identity
        OR actor.person holds requests.answer_any )
  # an identity with no principal can answer a question addressed to it; it can never approve
```

---

## 9. Human requests: approval and question

### 9.1 Two kinds

The glossary says a **Human request** is "a question or approval". They are now two kinds with different authority, so that clarification is answerable by the user and effect approval never is.

| | `approval` | `question` |
|---|---|---|
| Purpose | Gates one tool call whose Effect class policy says `ask` or `always` | Clarification the agent needs to continue ("which environment?") |
| Created by | The policy engine, in the park transaction (execution.md §6.2); one per gated call | The agent's `ask_user` tool, in a park transaction |
| Addressed to | Operator principals with `requests.approve` for its class and tool | The Trigger's sender by default; else the operators ([§9.4](#94-question-lifecycle-the-addressed-users-view)) |
| Answered by | An operator principal directly, or a **mapped person** through a relay | The addressee, directly or through the same relay identity; an operator with `requests.answer_any` |
| Endpoint | `POST …/requests/{id}/decision` with `decision: allow_once`, `allow_always` or `deny` | `POST …/requests/{id}/answer` (a choice or text, or decline) |
| What it unlocks | The one tool call it is bound to, once | Nothing but information |
| Content bound | `args_hash` and `view_digest`; deployment identities per trust-and-egress.md | none |
| Effect on trust | none | The answer is a data block at `min(user, Run exposure at park, answering credential ceiling)` (R8) |
| Default on expiry | deny (`human_requests.on_timeout`) | `no_answer` (a result "no answer was given") or `cancel_run` |
| Subtypes | `effect_gate`, `delivery_gate`, `skill_install`, `objective_proposal`, `memory_promotion`, `poison_review`, `restore_review`, `effect_reconcile`, `workspace_review` | none |
| Counts toward `max_parked_runs` etc. | yes | yes, plus `max_open_per_addressee` |

execution.md's `poison_review`, `restore_review`, `effect_reconcile` and `workspace_review` are operator-review requests: they are `approval` kind with that subtype, addressed to operators only. `delivery_gate` ([trust-and-egress.md §2.7](trust-and-egress.md#27-channel-deliveries-and-outcome-reports)) is addressed to the approvers configured for deliveries; `objective_proposal` is always an approval, because creating an Objective is not a sink and is never allowed implicitly ([trust-and-egress.md §7.7](trust-and-egress.md#77-objective-checklists-and-objective-creation)).

### 9.2 Data model and the structural guarantees

```text
human_requests(
  request_id PK, work_item_id, run_id, segment, tool_use_id,
  kind CHECK (kind IN ('approval','question')), subtype,
  state, created_at, expires_at,
  -- approval
  args_hash NULL, tool_ref jsonb NULL,                 -- name and definition hash
  effect_class NULL, egress bool NULL, destination jsonb NULL,
  -- both
  view jsonb, view_digest,                             -- rendered by the data service (§9.3)
  addressee jsonb,                                     -- {mode: operators|sender|principal|identity, …}
  prompt text NULL, options jsonb NULL, allow_free_text bool NULL,     -- question: agent-written, scrubbed
  answered_by jsonb NULL,                              -- {person, via, …}; see audit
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
* **The view is rendered by the data service** from the stored `tool_use` Session entry, never from text the runtime or the model supplies (FB-02 condition; FB2-15's "approval views rendered by the data service"). It is immutable; a policy or definition change invalidates the request and creates a new one.

The `view` (approvals):

```json
{
  "agent": "coder", "run_id": "run_5G1", "work_item_id": "wi_9KD2", "correlation_id": "issue-482:code:1",
  "triggered": { "source": "n8n-factory", "credential": "n8n-coder", "sender": null,
                 "ingress_trust": "external", "exposure": "external" },
  "tool": { "name": "git_push", "definition_sha256": "4c1e…", "declared_by": "operator" },
  "effect_class": "external", "egress": true,
  "destination": { "kind": "git_remote", "host": "github.com", "repo": "acme/shop" },
  "arguments": { "remote": "origin", "ref": "ao/issue-482" },
  "arguments_source": { "session_entry": 212, "scrubbed": true, "truncated": false },
  "referenced_files": [ { "path": "change.patch", "sha256": "8c0a…" } ],
  "policy": { "rule": "external=ask", "reason": "tool declared external with egress" },
  "offers": ["allow_once", "allow_always", "deny"],
  "always_allow_adds": { "destination": "acme-repos", "effect": { "verb": "git.push", "refs": ["refs/heads/agent/*"] } },
  "expires_at": "2026-12-16T10:03:00Z", "on_expiry": "deny"
}
```

`args_hash` and `view_digest = SHA-256(JCS(view))` are what an approver's call must repeat. `offers` and `always_allow_adds` are inside the digest, so the call confirms exactly what an "always allow" would add ([trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)). The binding rules (tool identity, deployment and account identities, referenced files) belong to trust-and-egress.md; the view shows them and the check in §8.5 enforces equality.

### 9.3 Approval lifecycle: the operator's view

**Direct (CLI).** The approver finds the request in the inbox, reads the rendered view, decides.

```text
$ ao inbox
AGENT     REQUEST  KIND      WAITING  EXPIRES  SUMMARY
coder     hr_8F2K  approval  4m       23h56m   external: git_push origin ao/issue-482 (github.com/acme/shop)
security  hr_3Q7M  question  1m       3h59m    to slack:U01ALICE  "Which environment should the scan target?"

$ ao approve hr_8F2K --agent coder
Request hr_8F2K   approval   effect class: external   egress: yes
Agent coder   run_5G1   work item wi_9KD2   correlation issue-482:code:1
Triggered by  n8n-factory via n8n-coder   ingress trust external   exposure external
Tool          git_push   definition sha256:4c1e…
Arguments     remote=origin  ref=ao/issue-482  (stored Session entry 212, scrubbed)
Files         change.patch sha256:8c0a…
Policy        external=ask
Expires       2026-12-16 10:03 UTC   on expiry: deny
Always allow  would add to acme-repos: git.push refs/heads/agent/*   (allow once changes no policy)
args_hash sha256:9a07…   view_digest sha256:e31b…
Allow once, always allow, or deny? [o/a/N] o
Allowed once by alice (token alice-laptop). The Run will resume.
```

**Relayed (Slack).** The common path, because chat is where operators are.

```mermaid
sequenceDiagram
    participant A as Harness / data service
    participant W as delivery worker
    participant S as Slack relay app
    participant P as person (Slack)
    A->>A: park transaction: request hr_8F2K, view, view_digest
    W->>S: ao.human_request.opened (signed)
    S->>A: GET view (relay credential, read_views)
    S->>P: message built from the data-service view<br/>buttons carry request_id and view_digest
    P->>S: clicks Approve (Slack signs the request)
    S->>S: verify Slack signature and timestamp, ack within 3 s
    S->>A: POST …/decision with on_behalf_of {slack, T01ABC, U01ALICE}
    A->>A: map identity to principal alice, check rights and relay bound, CAS on state=open
    A-->>S: 200 answered
    S->>P: update the message from the new state
    A->>A: audit: person alice, via relay slack-ao
```

* The relay builds its message from the **data-service view**, not from anything the agent wrote. The relay is operator-trusted to display it faithfully; the `view_digest` in the call proves which view it believes it showed, not that it showed it. That residual is why `direct_only` exists: for a class listed there (default: `destructive`), a relayed call is refused and only a direct operator call can approve.
* **Allow once only.** A relay offers allow once and deny; its message carries no "always allow" button, because that changes the agent's policy and is a direct operator call ([§8.5](#85-the-authorisation-function)).
* Slack requires the app to acknowledge an interaction within 3 seconds and to verify requests with a signing secret over the raw body and a timestamp within five minutes; the interaction payload names the acting `user` and `team`. The relay does that first, then makes the data-service call (the `response_url` it receives stays valid for 30 minutes and five uses, enough to update the message).
* **Evidence modes.** `assertion` (the baseline, per the decision): the relay states the identity and is trusted by its bound. `slack_signature` (hardening, optional per relay): the relay forwards the raw Slack request (body, timestamp, signature) as `on_behalf_of.evidence`, and the data service, which then holds the Slack signing secret, verifies it itself. A compromised relay can then no longer invent an approval; it can only replay a genuine one within five minutes against a request that is still open (the CAS makes the replay a no-op). The cost is that the data service learns Slack's payload format.
* **Race.** Two operators, or a relay and a CLI, deciding at once: the compare-and-set on `state='open'` leaves one winner; the other gets `409 request-closed` naming the winner.
* **After the decision.** An approval resumes the parked Run when every request of the park is resolved (execution.md §6.2). A denial appends a `tool_result` `{is_error: true, "denied by alice"}`; the optional comment is not in the result. The approver's free-text comment, if any, reaches the Context after the results as a data block at the trust cap of execution.md §6.4.

### 9.4 Question lifecycle: the addressed user's view

A question exists so a person can reply with information, not authority.

**Who is asked.** The data service sets `addressee` at creation from the Work item's envelope, not from anything the agent says:

| Envelope `sender` | Addressee |
|---|---|
| A principal (an operator via `ao trigger send` or `ao run`) | That principal |
| A relay identity (a Slack user who messaged the agent) | `{mode: identity, provider, team, user}`: that Slack user, and the mapped principal if any |
| None (a service credential with no human behind it: n8n pipelines, schedules) | `when_no_addressee`: `route_operators` (default: principals with `requests.answer_any`) or `refuse` (the `ask_user` call immediately gets a result "no one can be asked") |

`reply_route` on the Trigger chooses where the question is *posted* (a Slack channel or thread) and never who may answer.

**The user's experience** (Slack, via the relay):

```text
coder (run run_5G1, started by you at 10:42) asks:
  ┃ Which environment should the scan target?  (agent-written text)
  [ staging ]  [ production ]  [ Reply… ]  [ Decline ]
This answer is information for the agent. It cannot approve anything.
```

The question text is agent-written and untrusted. It is rendered by the relay as plain text in a quoted block under that fixed framing line, with links shown but not unfurled, and truncated at `max_prompt_chars`. The user picks an option or types free text (up to `max_answer_chars`); they can **decline**, which gives the agent "declined". They can also answer from the CLI if they are a principal: `ao answer hr_3Q7M --text "staging"`.

**What the system does with the answer.** `POST …/requests/{id}/answer`, in one transaction:

1. CAS on `state='open'` and `kind='question'` (the endpoint refuses an approval request: `409 wrong-kind`).
2. Check `may_answer` ([§8.5](#85-the-authorisation-function)): the actor is the addressee (same principal or same relay identity) or holds `requests.answer_any`. A different Slack user in the same channel gets `403`.
3. Write the `tool_result` for the `ask_user` call **in this transaction, by the data service**, as a user-origin data block with trust `min(user, Run exposure at park, answering credential's ceiling)` (R8). The Harness never labels it; execution.md I8 holds because this is one of the "data layer writes the result" exits of execution.md §6.4.
4. Mark the request answered, move the Work item `parked → resumable` when it was the last open request, write the audit row.

**What the answer can never do.** It cannot approve a tool call (separate endpoint, separate kind, composite foreign key in §9.2). It cannot raise the Run's trust: the cap is a minimum. If the answer says "yes, run `rm -rf`", the agent still needs a separate `approval` for that call from someone who holds the right. Free text cannot smuggle authority because there is nothing in the data model that reads it as authority.

**Limits.** At most `max_open_per_addressee` (3, *proposal*) open questions per person; an agent that reaches it gets "too many open questions" and continues without asking. Questions count towards the parked bounds of execution.md §6.5. `questions.default_timeout` (4 h, *proposal*), at most `human_requests.max_timeout`.

### 9.5 State machine and exits

Extends execution.md §6.3. States of one request:

```mermaid
stateDiagram-v2
    [*] --> open: park transaction
    open --> answered: approve decision, or question answer
    open --> denied: deny decision (approval only)
    open --> declined: addressee declines (question only)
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

The exits of a request, who writes each result entry, and the question rows (answered, declined, expired under `no_answer`, refused when no one can be asked) are owned by [execution.md §6.4](execution.md#64-every-exit-appends-a-tool-result-fb-06-condition); this document does not repeat the table.

### 9.6 Notification, inbox and reminders

* **Notification events** go to the agent's `relay` callbacks as `ao.human_request.opened` and `…resolved`, built in the park and answer transactions (outbox pattern). They carry the request ID, kind, agent, expiry and the addressee mode; the receiver fetches the view with its relay credential. Approval and question events are **never digested or suppressed**; informational events follow the Channel's policy.
* **Common inbox.** `ao inbox` and `GET /v1/operator/requests?state=open` return open requests across every agent the caller may act on, with kind, age and expiry (FB2-15 scenario 2). A relay posts into one channel for all its agents.
* **Reminders.** Approvals re-notify at 50% and 90% of the time left (`approvals.reminders`). Questions re-notify once at 50%.
* **Expiry** raises the operations.md alert (`AoHumanRequestExpiredDeny`) for approvals through the same relay path.

### 9.7 Abuse cases

| Attack | Mitigation |
|---|---|
| A compromised relay approves as anyone it maps | Bounded by its `approve` upper bound and `direct_only` classes; rate limits (`approvals_per_hour`); every call audited with person and relay; `ao_relay_approvals_total{relay,person}` alert on unusual volume; `slack_signature` evidence removes the ability to invent approvals |
| A stale Slack identity (someone left) | Remove it from `identities` and deploy; revoke the principal's tokens; `ao deploy --plan` lists identities mapped to principals with no tokens used in 90 days |
| An agent writes a question that phishes ("paste your API key") | Fixed framing line; plain text; no link unfurling; the answer is a data block at user trust and cannot become authority; secret scrubbing runs on answers before the model sees them (operations.md §4); an operator alert fires if a scrub rule matches an answer |
| An agent floods a user with questions | `max_open_per_addressee`; parked bounds; the storm breaker of operations.md §5.7 applies to approvals and is extended to questions |
| An orchestrator token leaks | It can submit and read its own Results within its rate, source and Budget limits, as `external`; it cannot approve, answer, read audit or touch other agents; revoke it and rotate |
| A callback URL is redirected to an attacker | Callbacks are operator-registered; Trigger URLs only within a `url_prefix` inside the callback's `outcome_callback` destination; no redirects; the broker's destination entry |
| Replay of a signed delivery | Timestamp tolerance, delivery ID, correlation dedup at the receiver |
| Enumeration of correlation IDs | `results.read:own` scoping; `404` for others' IDs |

---

## 10. Audit model

Every action in this document is an audit event. Events are rows in the per-agent append-only audit log that operations.md §3.6 chains (`prev_hash`, `hash`); the operator listener also writes cross-agent events to a fleet table for `ao audit`.

```text
audit_events(seq, at, agent, action, subject_type, subject_id,
             actor jsonb, correlation_id NULL, work_item_id NULL, request_id NULL,
             detail jsonb, prev_hash, hash)
```

**Actor.** Always names the person when there is one, and how the call reached the system:

```json
{
  "person": { "principal": "alice", "how": "relay_mapping",
              "identity": { "provider": "slack", "team": "T01ABC", "user": "U01ALICE" } },
  "via": { "credential": "slack-ao", "credential_id": "cred_7R2", "kind": "relay",
           "evidence": "assertion", "asserted_at": "2026-12-15T10:11:02Z" },
  "network": { "listener": "operator", "source_ip": "10.1.2.3" }
}
```

A direct call has `via: null` and `how: "token"` with `token_id`. A service credential's actor has `person: null`.

| Area | Events (action names) | Detail recorded |
|---|---|---|
| Triggers | `trigger.accepted`, `trigger.duplicate`, `trigger.coalesced`, `trigger.reattached`, `trigger.rejected`, `trigger.declassified` | source, credential, correlation hash, fingerprint prefix, trust stamped and its terms; rejection reason; for a declassification the attestation IDs, reason and principal |
| Results | `result.created`, `result.read`, `results.listed`, `result.acked`, `result.replayed` | status, outcome type, `result_id`, schema ID, attestation `kid`; ack disposition; replay author |
| Deliveries | `delivery.attempt`, `delivery.delivered`, `delivery.exhausted`, `callback.paused`, `callback.resumed`, `callback.secret_rotated` | attempt, response status, latency, error class; never a body |
| Artefacts | `artefact.published`, `artefact.link_issued`, `artefact.fetched`, `artefact.expired` | sha256, bytes, credential, link expiry |
| Human requests | `request.opened`, `request.answered`, `request.denied`, `request.declined`, `request.expired`, `request.cancelled`, `request.invalidated`, `request.relay_refused` | kind, subtype, `args_hash`, `view_digest`, effect class, tool definition hash, decision (`allow_once`, `allow_always`, `deny`), comment length, answer SHA-256 and length (never the text), result entry ID, refusal reason |
| Identity | `token.issued`, `token.revoked`, `credential.rotated`, `grants.deployed`, `auth.denied` | principal, token ID, file hash and diff for grants |
| Egress | `egress.always_allowed`, `egress.config_deployed` | destination, the effect added, request ID, principal, config version and diff ([trust-and-egress.md §3.9](trust-and-egress.md#39-allow-once-and-always-allow)) |
| Controls | `work.cancelled`, `work.unblocked`, `work.abandoned`, `parked.expired` | as execution.md §4.5 |

* **What the approver saw is recoverable.** An approval row stores the `view_digest` and the request keeps its immutable `view`; the audit event references both, so a review can show the exact rendering that was decided on and by whom, and through which relay.
* **Content is not copied into audit.** Prompts, answers and arguments live in the Session and the request row, where redaction reaches them (ledger FB-11); audit keeps hashes, lengths and IDs, so erasure never needs to rewrite the chain.
* **Ledger.** Consumed approvals, revoked tokens, correlation bindings, `result_id`s and acknowledgement receipts are written to the external security ledger before the database commit (operations.md R-B5, [data-platform.md §5.4](data-platform.md#54-the-ledger)), so a restore cannot make an approval usable twice or a correlation ID reusable.
* **Queries.** `ao audit --request hr_8F2K`, `--principal alice --since 7d`, `--correlation issue-482:code:1`, `--credential n8n-coder`. Right `audit.read`.

---

## 11. CLI

Authentication: `ao login --server https://ao.example.internal` stores an operator token (OS keychain where available, else a `0600` file); `AO_TOKEN` overrides, and `AO_AGENT` or `--agent` selects the agent where the command needs one. Machine-readable output with `--json`.

### 11.1 `ao approve`

```text
ao approve <request-id> [--agent A] [--deny] [--always-allow] [--comment TEXT] [--yes] [--args-hash PREFIX]
```

Shows the data-service-rendered view of an `approval` request ([§9.3](#93-approval-lifecycle-the-operators-view)) and asks for confirmation. The default decision is allow once. `--always-allow` is accepted only for a direct call by a person whose role grants `always_allow` for the class, and the view prints what it would add to the destination entry. `--deny` denies. In non-interactive use, `--yes` requires `--args-hash` (at least 8 hex characters) so a script cannot approve something other than what it was shown; the command fetches the view, compares, and refuses on a mismatch. Calls `POST …/decision`. Exit codes: 0 decided, 1 refused (`403`, `409`), 2 usage. Calling it on a `question` fails with `wrong-kind` and points to `ao answer`.

### 11.2 `ao answer`

```text
ao answer <request-id> [--agent A] (--choice VALUE | --text TEXT | --file PATH | --decline)
```

For a `question` addressed to the caller (principal or mapped identity) or any question if the caller holds `requests.answer_any`. Shows the question, its addressee and the cap that applies ("your answer is information for the agent; it is recorded as `user` trust"). Calls `POST …/answer`.

### 11.3 `ao results`

```text
ao results get <correlation-id> [--agent A] [--wait [--timeout 30m]] [--json]
ao results get --work-item <id>
ao results list [--agent A] [--state pending|final|undelivered|unacked|exhausted] [--since TIME] [--after SEQ]
ao results replay <correlation-id> [--callback ID]            |  ao results replay --state exhausted --since TIME
ao results ack <correlation-id> --disposition accepted|rejected [--reason TEXT]
ao results artefacts <correlation-id> [--download DIR]
ao results verify <result.json | attestation.jws>
ao results reconcile [--agent A]          # compare the external ledger with GET /v1/results?after=; run by `ao restore --release`
```

`get --wait` polls with the `Retry-After` the service gives and exits when the Result is final; exit codes: 0 `succeeded`, 10 `failed`, 11 `cancelled`, 12 `expired`, 20 timed out, 30 not found or retired. `verify` checks a Result or attestation against the published keys and prints the claims, for debugging an orchestrator integration. `artefacts --download` uses the caller's credential and verifies each file's SHA-256.

### 11.4 Related commands

| Command | Purpose |
|---|---|
| `ao inbox [--kind approval or question] [--agent A]` | Open requests across agents |
| `ao requests show <id>` | The immutable view and the request's history |
| `ao trigger send --agent A --source S [--correlation-id C] --text T [--callback ID] [--wait]` | Submit a Trigger as an operator (testing and the acceptance slice) |
| `ao callbacks list, create, test, rotate, pause, resume <id>` | Callback operations; `test` sends a signed `ao.ping` |
| `ao operator token create, list, revoke` | Tokens ([§8.1](#81-principals-and-tokens)) |
| `ao audit …` | [§10](#10-audit-model) |
| `ao work cancel`, `ao work unblock`, `ao work abandon`, `ao parked …` | execution.md §4.5, §6.7 |
| `ao grants check` | The validation of [§8.4](#84-validation-ao-deploy-ao-grants-check) without deploying |

---

## 12. API summary

| Endpoint | Listener | Caller | Purpose |
|---|---|---|---|
| `POST /v1/triggers` | ingress (gateway) | service, relay | Submit a Trigger |
| `PUT /v1/blobs/{sha256}` | ingress | service, relay | Upload an attachment (ownership by full upload) |
| `POST /v1/work/{cid}/cancel` | ingress | service (own) | Cancel a correlated Work item |
| `GET /v1/results/{cid}` | ingress | service | One Result, or pending state |
| `GET /v1/results?after=&limit=` | ingress | service | Reconcile in commit order |
| `POST /v1/results/{cid}/ack` | ingress | service | Processing acknowledgement |
| `GET /v1/artefacts/{id}?exp&cid&sig` | ingress | service | Signed artefact download |
| `GET /v1/result-schema` | ingress | service | The declared fields schema and versions |
| `GET /v1/.well-known/ao-keys` | ingress | any credential | Provenance public keys |
| `POST /v1/operator/agents/{a}/triggers` | operator | operator (`trigger.submit`) | Submit a Trigger as an operator (`ao trigger send`) |
| `GET /v1/operator/agents/{a}/results/{cid}`, `…/results?after=`, `…/artefacts/{id}` | operator | operator (`results.read`) | The operator forms of the Result and artefact reads (`ao results`) |
| `GET /v1/operator/requests` | operator | operator, relay | Inbox across agents |
| `GET /v1/operator/agents/{a}/requests/{id}` | operator | operator, relay (`read_views`) | The immutable view |
| `POST /v1/operator/agents/{a}/requests/{id}/decision` | operator | operator, relay | Approve or deny an `approval` |
| `POST /v1/operator/agents/{a}/requests/{id}/answer` | operator | operator, relay | Answer a `question` |
| `POST /v1/operator/agents/{a}/results/{cid}/replay` | operator | operator | Replay a delivery |
| `…/callbacks/{id}/test`, `…/pause`, `…/resume`, `…/rotate` | operator | operator | Callback management |
| `GET /v1/operator/audit` | operator | operator (`audit.read`) | Audit queries |
| `POST /v1/operator/tokens`, `DELETE …/{id}` | operator | operator | Tokens |

All writes accept `Idempotency-Key` (TD-6); `…/decision` and `…/answer` are also idempotent through the compare-and-set, and repeating a call that already won returns the same response. The `Idempotency-Key` header is an IETF Internet-Draft (draft-ietf-httpapi-idempotency-key-header-09, not an RFC) that TD-6 already follows by convention.

`decision` body (approval): `{"decision": "allow_once" | "allow_always" | "deny", "args_hash": "sha256:…", "view_digest": "sha256:…", "comment": "…", "on_behalf_of": {…}}`. `answer` body (question): `{"choice": "staging"}`, `{"text": "…"}` or `{"declined": true}`, with the same `on_behalf_of` for relays. Responses: `200 {request_id, state, remaining_open, work_item_state}`; errors `403 not-authorised` (with the failed clause), `409 request-closed` (naming the winner), `409 view-mismatch`, `409 args-mismatch`, `409 wrong-kind`, `422`.

---

## 13. Capacity and parameters

Per agent (decision 5; [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md)): 500 Runs a day, 10 Triggers a second in bursts, about 20 model calls a Run. Everything below is a target until measured.

| Quantity | Derivation | Value |
|---|---|---|
| Results | one per terminal Work item; correlated Triggers are a subset of Runs plus expiries and cancellations | at most about 500 a day, so 0.006 per second on average |
| Intake burst | the decision; the token bucket of §2.6 and execution.md `Q_cap` bound it | 10 per second; sustained burst of 60 s is 600 Triggers, more than a day's Runs, so bursts above the queue cap are rejected, not accepted and dropped |
| Deliveries | one per results callback per Result, plus replays and acknowledgement redeliveries; during a 72 h receiver outage up to 10 attempts per delivery | about 500 to 1,000 rows a day; up to about 15,000 attempts (1,500 rows, 10 attempts each) in the worst outage |
| Result row size | typical 8 KiB, cap 32 KiB fields plus 4 KiB summary | 4 MiB a day typical, 18 MiB a day worst; 90 days is about 360 MiB typical, 1.6 GiB worst, per agent; counts toward operations.md R-G3 quotas |
| Tombstones | one per correlation ID | about 180,000 a year; negligible |
| Operator API | approvals, answers, inbox reads | tens a day per agent; rate-limited at 5 per second per principal |
| Reads | orchestrator `GET` and list | 2 per second per credential; at least 5 s between polls of one ID |
| Result sequence | a counter row locked in the terminal transaction | at 500 a day the lock is held for milliseconds |

**Parameters (proposals).**

| Parameter | Default | § |
|---|---|---|
| Correlation ID length and charset | 200, `[A-Za-z0-9._:~-]` | 2.2 |
| Trigger body, text part, parts | 256 KiB, 64 KiB, 32 | 2.2 |
| Attachments per Trigger | 10, 25 MiB | 2.2 |
| `max_coalesced` (same correlation) | 20 | 2.5 |
| `fields`, `summary`, artefacts per Result | 32 KiB, 4 KiB, 20 | 3.3 |
| `max_repair_turns` | 2 | 3.3 |
| `blocked_result_timeout` | 24 h | 3.1 |
| Result retention, tombstone | 90 days, permanent | 3.7 |
| Retry schedule, window, attempt timeout | §4.4 table, 72 h, 15 s | 4.4 |
| Webhook timestamp tolerance | 5 min | 4.3 |
| `ack_timeout`, ack redeliveries | 15 min, 5 | 4.5 |
| Callback `max_in_flight` | 4 | 4.7 |
| Circuit breaker | 10 consecutive failures, 10 min | 4.4 |
| Artefact link TTL, retention, size | 15 min, 30 days, 50 MiB / 200 MiB | 5 |
| Operator token lifetime | 90 days, max 365 | 8.1 |
| `max_prompt_chars`, `max_answer_chars` | 1,000, 4,000 | 9.4 |
| `max_open_per_addressee` | 3 | 9.4 |
| Question timeout | 4 h (at most `human_requests.max_timeout`, 7 d) | 9.4 |
| Approval reminders | 50%, 90% | 9.6 |
| Relay `approvals_per_hour` | 30 | 8.3 |

`agent.yaml` additions (starting shape):

```yaml
triggers:
  sources:
    n8n-factory: { dedup: { window: 24h }, coalesce: { window: 0s }, rate: { burst: 10, per_second: 2 } }
    slack:       { dedup: { window: 24h }, coalesce: { window: 2s } }
result: { … }                         # §3.3
human_requests:
  default_timeout: 24h
  on_timeout: deny
  max_timeout: 7d
  approvals: { reminders: ["50%", "90%"] }
  questions:
    default_timeout: 4h
    on_timeout: no_answer             # or cancel_run
    when_no_addressee: route_operators   # or refuse
    max_open_per_addressee: 3
    max_prompt_chars: 1000
    max_answer_chars: 4000
```

---

## 14. Acceptance tests

Run against the real data service and Postgres with the faux provider and a recording HTTP receiver. C24 is the two-agent slice that follows M3 directly (FB2-12): an exchange through the real contract before memory work, using n8n and a Kestra flow as clients.

| # | Test |
|---|---|
| C1 | Three Triggers with three correlation IDs inside one debounce window yield three Work items and three Results; none is merged (R2) |
| C2 | Ten concurrent Triggers with one correlation ID and one fingerprint yield one Work item and one Result; nine get `200` |
| C3 | Same ID, different fingerprint: `409`, unless both set `same_correlation` and the item is queued, when the parts merge and a retried duplicate of the second is `200` |
| C4 | A correlated Trigger with `delivery: steer` is `422`; a correlated Trigger is never merged into a running Run |
| C5 | A quiet success (`nothing_to_report`) is delivered with notification policy set to suppress |
| C6 | Kill the data service between the terminal commit and the first attempt: the delivery happens after restart; no second `results` row (R1) |
| C7 | A receiver failing five attempts then succeeding: one effective processing; `delivery_id` constant; each attempt validly signed; timestamps rise; no two attempts in flight at once |
| C8 | A receiver that answers `2xx` and never acknowledges: redelivered on schedule, then `delivered_unacked` and an alert |
| C9 | Receiver down 80 h: `exhausted`, alert, `GET` works throughout, `ao results replay` delivers with a new `delivery_id` and the same `result_id`; the receiver's dedup makes it a no-op |
| C10 | A resubmitted correlation ID after Work-item purge returns `410`, never new work (R4) |
| C11 | Cancel racing completion, many iterations: exactly one terminal Result |
| C12 | An agent submits schema-invalid fields: repaired within two turns, else `failed/result_invalid`; no delivery carries invalid fields; a forged stored entry cannot bypass the second validation |
| C13 | Attestation: valid; tampered `fields`; stripped; unknown `kid`; issuer not accepted; artefact digest mismatch. Each of the last four is `422` (no silent downgrade) |
| C14 | Trust: the table of §6.2, case by case, including `declared_trust` that tries to raise |
| C15 | Artefact link: valid; expired; tampered signature; wrong credential; right credential without `artefacts.read`; range request; after retention `expired: true` |
| C16 | A `service` credential calls `…/decision`: `403`, and no row can record an approval without a person (CHECK). A `question` ID sent to `…/decision`: `wrong-kind`. Inserting a journal `start` that cites a `question` request fails the foreign key |
| C17 | Relay approval: mapped person with the role passes; mapped person without it, unmapped identity, `direct_only` class, exceeded relay bound, exceeded rate and a relayed `allow_always` each get `403`; the audit row has `person` and `via` |
| C18 | Two decisions racing (relay and CLI): one winner, one `409 request-closed` naming it; an expiry racing an answer: one winner |
| C19 | A question addressed to Slack user U1: U1 passes; U2 `403`; an operator with `requests.answer_any` passes; the stored answer's trust is at most `user` and at most the Run's exposure; an answer text reading "approve" does not release a gated call |
| C20 | `when_no_addressee`: `route_operators` sends to operators; `refuse` returns the result at creation; `max_open_per_addressee` is enforced |
| C21 | Kestra's built-in `signature` check accepts `ao-body-signature` made with the secret string as issued **(settles the [INFERENCE] of §4.3)**; n8n's Crypto Hmac reproduces it from the raw body |
| C22 | Listener separation: a `runtime` token on the gateway or the operator listener, an `operator` token on the gateway or the runtime listener, a `service` token on the operator listener: all `401` |
| C23 | Revoke a token or credential: the next request fails with no cache delay; revocation is in the external ledger |
| C24 | The slice: n8n submits to `coder`; the router receives the Result, hands the attested Result and patch to `reviewer`; the loop runs to `security`; an approval request raised by `coder` mid-chain is approved through the Slack relay by a mapped person; the correlation IDs make every step restartable; killing n8n mid-chain and restarting it loses nothing |
| C25 | After a restore, a correlation ID in the ledger but not in the database produces one `lost_in_restore` Result and refuses resubmission as new work |
| C26 | A `grants.yaml` that breaks V1 to V13 is refused by `ao deploy` with the rule number; V7 warns when a gated class has no approver |
| C27 | Always allow: a person whose role has `always_allow` for the class chooses it directly and the destination entry gains exactly the effect the view showed (audited as `egress.always_allowed`); the next call of that effect needs no approval; a person without the parameter, a class in `egress.always_allow_forbidden` and a relay each get `403`; approvals given earlier stay valid |
| C28 | Callbacks: a `service` credential cannot register one; a callback whose URL falls under no `outcome_callback` entry is refused by `ao deploy`; the delivery worker holds no database credential and its only route out is the broker; an `erasure` callback receives no subject and no content |
| C29 | Declassification: an operator token with the `declassify` right ignores a named attestation and the audit names the principal; the same body from a `service` credential or a relay is `422 declassify-not-allowed` |

---

## 15. Amendments to other documents

What this document needs from other documents, and where each stands.

| Document | Change | Status |
|---|---|---|
| `GLOSSARY.md` | **Result**, **Correlation ID**, **Callback**, **Attestation**, **Operator principal**, **Service credential**, **Relay**; an Outcome is one field of a Result; a **Human request** has two kinds; a **Parked run** resumes the same Work item | Applied |
| ADR-0015, ADR-0019 | Targets (500 Runs a day, 10 Triggers a second) and topology A in ADR-0015; the contract and the principals as [ADR-0019](../adr/0019-orchestrator-contract-and-operator-principals.md) | Applied |
| `architecture.md` | Intake with correlation IDs; inbound adapters in the gateway; "between agents" through the Trigger API and signed Results; Human-in-the-loop with two kinds, principals and relays | Applied |
| `technical-decisions.md` | TD-5 and TD-6 list `POST /v1/triggers`, `/v1/results`, `/v1/artefacts`, `…/decision` and `…/answer`; TD-8 notes the credential kinds `service` and `relay`; TD-13's `deliveries` is a plain outbox table, not pgmq | For its owner |
| `execution.md` | §6.4 question exit rows; a correlated crash-limit item lands `blocked(poison_review)` and `ao work retry` applies to `blocked` only (R1, R6); `blocked_result_timeout`; `human_requests.kind` plus `subtype`; the terminal transaction writes the `results` and `deliveries` rows of §3.5 | Applied |
| `operations.md` | §3.6 credential kinds `service`, `relay` and `internal`, and principals; §3.7 secret inventory (callback signing secrets held by the delivery worker, the per-agent provenance key held by the data service, the artefact-link HMAC key held by the gateway); R-B5 correlation bindings, `result_id`s and acknowledgement receipts; R-B6's receiver reconciliation is `ao results reconcile`; §6.3 metrics of §4.9 and `ao_relay_approvals_total`; §8.1 commands | Applied |
| `memory.md` | MEM-7.1: the envelope's `trust_ceiling` is `min(credential ceiling, sender cap)`; `declared_trust`, `part_trust[]`, `sender`, `credential_kind`, `channel_id` and `lineage_ids` are read-only fields; nothing else changes | Applied |
| `roadmap.md` | The two-agent slice (C24) directly after M3 (FB2-12, CX2-06); `grants.yaml` validation in `ao deploy` by M3; `ao approve` and the Relay in M4 | Applied |

---

## 16. External facts relied on

Checked on 2026-12-15 from the pages below. "Not found" means the documentation page was read and does not list the capability.

| Fact | Source |
|---|---|
| n8n Wait, "On Webhook Call": resume URL generated at run time, available as `$execution.resumeUrl`, unique per execution; several Wait nodes in one workflow are resumed sequentially as the URL is called; authentication Basic, Header, JWT or none; HTTP method selectable; IP allowlist; optional limit on the wait; "Webhook Suffix"; partial executions change the URL | [n8n Wait node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/) |
| n8n Webhook node: authentication Basic, Header, JWT, n8n user OAuth2 (HMAC signature verification not found among them); **Raw Body**, IP allowlist, "Only Run If", response modes (immediately, last node, Respond to Webhook node); maximum payload 16 MB by default | [n8n Webhook node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/) |
| n8n Crypto node has an **Hmac** action (SHA-256 among others; hex or base64 output; a secret from a Crypto credential) | [n8n Crypto node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.crypto/) |
| Kestra Webhook trigger: URL contains a secret `key`; GET, POST, PUT; `fetchType`; `wait` and `returnOutputs`; `signature` (HMAC-SHA1/256/512 over the raw body, configurable header and prefix, hex only, `401` and no execution on failure, v2.0.10 or later); "a valid signature does not stop the same signed request from being sent again"; interpolating request values into script `commands` executes them, pass them through `env` | [Kestra Webhook trigger](https://kestra.io/docs/workflow-components/triggers/webhook-trigger) |
| Kestra Pause: stays `PAUSED` until resumed from the UI, by the `/executions/{id}/resume` API, or after `pauseDuration`; `inputs` collected at resume; a paused execution survives restarts and can last days or weeks; `resumed.by` records the resumer (user name or service-account name) | [Kestra Pause](https://kestra.io/plugins/core/flow/io.kestra.plugin.core.flow.pause), [Pause and resume guide](https://kestra.io/docs/how-to-guides/pause-resume) |
| Kestra Resume task (`io.kestra.plugin.kestra.executions.Resume`) takes `executionId`, `kestraUrl`, `auth`, optional `inputs`; the REST route is `POST /api/v1/{tenant}/executions/{executionId}/actions/resume` | [Resume task](https://kestra.io/plugins/plugin-kestra/kestra-executions/io.kestra.plugin.kestra.executions.resume), [Kestra Python SDK, ExecutionsApi](https://github.com/kestra-io/client-sdk/blob/main/python/python-sdk/docs/ExecutionsApi.md) |
| Kestra `system.correlationId`: set at execution creation, immutable, Enterprise and Cloud; webhook flows use a custom label; the duplicate check "is not atomic", so uniqueness should be enforced where the execution is triggered | [Kestra idempotency guide](https://kestra.io/docs/how-to-guides/idempotency) |
| Standard Webhooks v1.0.0: headers `webhook-id`, `webhook-timestamp`, `webhook-signature`; symmetric signature is `base64(HMAC-SHA256(key, "id.timestamp.payload"))` with `v1,` prefix and a `whsec_` secret of 24 to 64 bytes; several space-separated signatures allow rotation; constant-time comparison; timestamp tolerance; `webhook-id` as idempotency key; retries with exponential backoff and jitter over days (example schedule to 75 h); timeout 15 to 30 s; `2xx` success, `3xx` failure, `410` disables the endpoint, `429`/`502`/`504` throttle; SSRF guidance; payloads under about 20 KB | [Standard Webhooks specification](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md) |
| Slack: requests signed with a signing secret; `X-Slack-Signature` is `v0=` plus HMAC-SHA256 of `v0:timestamp:rawbody`; reject timestamps more than five minutes old; use a constant-time compare. Interactivity must be acknowledged with `200` within 3 seconds; the payload names the interacting `user` and the `team`; `response_url` is valid for 30 minutes and five uses | [Verifying requests from Slack](https://docs.slack.dev/authentication/verifying-requests-from-slack/), [Handling user interaction](https://docs.slack.dev/interactivity/handling-user-interaction/), [block_actions payload](https://docs.slack.dev/reference/interaction-payloads/block_actions-payload/) |
| JOSE: `EdDSA` is a polymorphic algorithm identifier that RFC 9864 deprecates in favour of fully-specified `Ed25519` and `Ed448`; the `OKP` key type and Ed25519 in JWS are from RFC 8037 | [RFC 9864](https://www.rfc-editor.org/rfc/rfc9864), [RFC 8037](https://www.rfc-editor.org/rfc/rfc8037) |
| JSON Canonicalization Scheme: deterministic property ordering and ECMAScript number serialisation within the I-JSON subset; an informational RFC | [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) |
| `Idempotency-Key` is still an Internet-Draft (draft-ietf-httpapi-idempotency-key-header-09, November 2026); it describes a payload fingerprint, and reuse of a key with a different payload is an error | [IETF datatracker](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) |
| Transactional outbox: the relay can publish more than once, so consumers must be idempotent (CX2-06's source) | [microservices.io](https://microservices.io/patterns/data/transactional-outbox.html), as cited in codex-critique-2.md |

Not verified against a primary source (**[INFERENCE]**), each tied to a test: that n8n has no documented incoming-webhook HMAC check beyond what is listed (C21 uses the Crypto node); that Kestra HMACs with the secret string's bytes (C21); the shape of an n8n resume URL (§7.4: register the prefix from a real one); that common JOSE libraries accept `alg: Ed25519` (`ao results verify` is the reference verifier; only the data service's own verification matters for trust); that Slack's `response_url` limits and signing rules are unchanged at implementation time.

---

## 17. Findings closed

| ID | Finding or condition | Where |
|---|---|---|
| CX2-06 | Machine completion envelope separate from human delivery policy; stable logical operation ID (correlation), attempt and delivery IDs; exactly one terminal state, including quiet success, cancellation and expiry; authenticated correlation and durable receiver deduplication; lookup after callback loss; late-result, timeout and replay rules; a supported dedup horizon, with expired identities never becoming new operations | §2.5, §3, §4 (esp. §4.8), R1 to R6 |
| FB2-12 | Correlation ID; exactly one terminal callback per accepted Trigger; a result schema instead of prose; artefact export path; the contract exercised straight after M3 | §2, §3, §5, §7, C24, §15 |
| FB2-15 | Individual operator principals; scoped service roles that can never approve; relayed approvals carrying a person asserted by an operator-trusted integration, with person and relay audited; approval views rendered by the data service; a common inbox; a user-answerable `question` kind at `user` trust that can never approve | §1.2, §8, §9, §10 |
| FB2-06 | Separate listeners per audience; a named delivery worker with an allowlist; the ingress and operator surfaces split from the runtime | §1.3, §1.4, §4.9 |
| CX2-02, FB2-02 | A trust ceiling per ingress credential, default `external`; `declared_trust` that can only lower; attested Results; the receiver takes the minimum; declassification only by an operator; the trust model itself is trust-and-egress.md's ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)) | §2.3, §3.2, §6 |
| FB-02 (conditions) | The operator surface shows arguments from the stored Session entry, not runtime text; operator credentials the runtime never holds; trust stamped at authenticated ingress; the data service derives answer trust | §9.2, §9.4, §1.2, R10 |
| FB-06 / CX-06 (user-answer parts) | Every exit of a question appends a result; the answer text cannot raise trust | §9.4, §9.5 |
| CX-07 (carrying part) | The approval is bound to `args_hash` and `view_digest`, checked on every decision; the binding rules themselves are trust-and-egress.md's | §9.2, §8.5 |
| CX2-07 (operator-visible part) | Questions share the parked-population bounds, plus a per-addressee cap | §9.4 |
| Ledger decision 5 | Operator API on the data service; operator credentials the agent never holds; used by `ao` or an orchestrator; trust stamped at intake in the data service | §1, §8, §11 |
| FB2-03 (callback egress) | Callback delivery goes through the broker, to destinations the operator declared | §1.4, §4.1, §4.9 |
| FB2-11 (the artefact source) | Attachments land in the Run's scratch area; `publish_artefact` reads through `fs.read` | §5 |
| CX2-08, FB2-20 (the platform side) | Erasure is complete inside the platform by the lineage cascade; `erasure` callbacks tell receivers | §3.7, §4.1 |

---

## 18. Open

| Item | What is open | Written to work either way |
|---|---|---|
| Erasure outside the platform (CX2-08, FB2-20) | Orchestrator-side copies of Results, attestations and artefacts are outside the guarantee; whether n8n or Kestra integrations that honour the `erasure` callback are shipped | The platform side is complete (§3.7); `ao delete` reports which callbacks received the event |
| Capacity model (FB2-08) | The numbers of §13 and execution.md's `Q_cap` for 10 Triggers a second | Mechanisms independent of values |
| SSO | OIDC token validation, claim mapping, session lifetime | Token resolution is the only seam (§8.1) |
| Quorum approvals | A two-person rule for `destructive`; not designed, because the compare-and-set of execution.md §6.3 assumes one decision per request | `direct_only` and role separation are the current control |
| Unverified details | The [INFERENCE] items at the end of §16, each with a test | Tests C21 and the spike for §7.4 |
| Receiver library support | `Ed25519` as a JOSE `alg`; Standard Webhooks `v2a` for receivers that want asymmetric callback signatures | `ao results verify`; `v2a` behind the same header (§4.3) |

Resolved since the first draft: the trust-model shape (trust gates sinks; `trust.level` is the minimum of ceiling, ingress trust and the Run's exposure, [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)); topology and key storage (data-platform.md §1, §3, §4; trust-and-egress.md §4.5); the workspace model (execution.md §2.5); callback egress (the broker, [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)); the execution.md reconciliation (§3.6); the roadmap placement of C24 and `grants.yaml` validation.
