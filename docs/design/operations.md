# Operations specification

Budgets and accounting, migrations and upgrades, identity and secret operations, secret scrubbing, tool declarations, and observability including `pukumahi inspect`. Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md). Rationale for contested choices lives in the ADRs and in [the rebuttal ledger](../reviews/rebuttal-ledger.md); [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) sets the load target.

Nothing here is implemented. Names of tables, endpoints, CLI flags and files are indicative; the owner of each component finalises them in code. External facts were checked against the sources linked in [Sources](#sources); anything not checked is tagged `[INFERENCE]` or `[UNVERIFIED]`.

## 0. Scope, assumptions and decisions

### 0.1 What this document owns

| § | Area |
|---|---|
| 1 | Budgets and accounting; the price table; provider keys and rate limits; capacity-derived defaults |
| 2 | Migrations, upgrades, the outage window |
| 3 | TLS boundary, secret distribution, credentials, operator principals, the secret inventory |
| 4 | Secret scrubbing |
| 5 | Tool declarations |
| 6 | Observability: spans, metrics, alerts, `pukumahi inspect`, Harness readiness |
| 7 | What operations needs from backup, restore and cluster governance (owned by [data-platform.md](data-platform.md)) |
| 8 | Commands, files and settings |

### 0.2 Interfaces assumed from other specifications

These belong to other owners. If their final shape differs, only the names here change.

| Assumed interface | Used in | Source |
|---|---|---|
| A **process incarnation**: a Harness process registers with its data service and receives an `incarnation_id`. Work-item claims, epochs and open model-call attempts belong to an incarnation. There is no wall-clock lease expiry and no ownership heartbeat. A new registration fences the previous incarnation (its next write returns 409) and takes over its open claims in the same transaction. A clean shutdown retires its incarnation, so the successor resumes without counting a crash | §1.9, §2.6 | [execution.md §3](execution.md) |
| The journal, claim epochs and fencing | §1.9, §2.6 | [execution.md §3](execution.md) |
| Operator API with operator credentials the agent never holds; the `pukumahi` CLI is its client | §1.8, §3, §5 | [orchestration-and-operators.md](orchestration-and-operators.md) |
| Tool policy runs in the Harness and reads declarations as read-only input | §5 | [trust-and-egress.md §2](trust-and-egress.md) |
| One data service for the platform, one Postgres server with a database per agent ("Topology A"). The data service holds a bounded psycopg pool per agent database | all | [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md), [ADR-0018](../adr/0018-one-data-platform-per-factory.md), [data-platform.md](data-platform.md) |
| [data-platform.md](data-platform.md) owns backup and restore, cluster resource governance, Postgres configuration, listeners and networks, the credential-kind table, and the placement of platform-level state (credential registry, principals) | §2, §3, §7 | [data-platform.md](data-platform.md) |
| A **broker** (credential broker plus egress proxy) is the only process with a route out. It holds effect credentials, brokers the Harness's tunnel to its model provider (end-to-end TLS; the broker never sees prompts or the provider key), and runs outbox delivery as a separately scheduled module | §1.8, §3.7, §4.6 | [trust-and-egress.md §5](trust-and-egress.md), [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md) |
| Tool runner slots (one container per slot, no route of their own), persistent areas per slot, per-Run scratch | §4.6 | [execution.md §1, §2](execution.md), [ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md) |
| Principals, roles and the closed list of service rights | §3.6a | [orchestration-and-operators.md §1.2, §8](orchestration-and-operators.md); the credential-kind table in [data-platform.md §3.1](data-platform.md#31-credential-kinds-and-listeners) |

### 0.3 Decisions

- **Capacity** per agent: up to 500 Runs a day, about 20 model calls per Run, 10,000 model calls a day, 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents per platform (ADR-0015).
- **Budget** in v1 is the per-Run cap, charged when each call settles. A Run stops when its spend reaches the cap and can exceed it by at most one call (§1.5); unknown spend stays charged (§1). Nothing is reserved before a call. A daily Budget, with per-call reservation, is Later (§1.13).
- **Provider limits** are per agent key: each agent's Harness holds its own provider workspace or project key, which gives attribution and per-workspace or per-project limits. Organization-level limits are shared by every agent on the account. There is no platform limiter (§1.8).
- **Identity** is a per-agent credential exchanged for short-lived tokens. Operators are individual principals with three fixed roles; each 15-minute token is obtained by sending one signed login assertion made with the operator's Ed25519 key; service credentials never approve (§3).
- **TLS** is required on every connection that crosses a host boundary. On a single Compose host there is no internal PKI (§3.2).
- **Telemetry** has one profile, with no setting: spans carry identifiers, enumerations, counts, durations, costs and the opaque entry and journal references that `pukumahi inspect` resolves. Content is reached through `pukumahi inspect`, never exported (§6.5, §6.8).
- **Migrations** are expand-only with an additive API until the first contract migration (§2).

## 1. Budgets and accounting

**Guarantee, stated exactly.** A Run is charged call by call as each call settles, and a call can start only while the Run's spend is below its limit. Charged spend therefore never exceeds the limit by more than one call's worst case (§1.5), *under the configured price table*, provided the prompt cap holds (§1.5, with violations measured). It is a cap under a configured price schedule, not the provider's invoice. Spend whose outcome is unknown is charged at its worst case, marked estimated, and stays charged (§1.6). The output of one call is bounded by `max_tokens`, which the provider enforces.

### 1.1 Scopes

v1 has two scope kinds:

- **`run`**: the Run's `max_cost_usd`. Every Run-side model and embedding call (turns, compaction, `done_when` evaluators, recall embeddings) is charged to it when it settles. A scope has at most one open attempt at a time; a second call waits (§1.5).
- **`job`**: one Memory upkeep job (extraction, embedding of new Facts, embedding backfill), with limit `budgets.memory.job_max_cost_usd`. A job's attempts record `source_run_id` when the job processes the entries of exactly one Run, so Memory spend per Run is a query over `attempts`; Memory cost gates are expressed per Run (dollars per Run or share of Run spend, [memory.md](memory.md)).

`max_turns` and `max_minutes` are not money and are enforced by the loop; the Run's wall-clock Budget is paused while the Run is parked or the Harness is in the outage pause of §2.6.

### 1.2 Price table

Prices are an operator-owned input. The agent and its Application cannot change them, because an agent that controls its own prices controls its own spend. The file is `prices.yaml` (name indicative), loaded by `pukumahi deploy` through the operator API into immutable, hash-addressed versions.

**Why the table is structured.** Vendor pricing is not one number per model. The Anthropic pricing page ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)) shows, at the time of writing:

- cache writes at 1.25x (5-minute) or 2x (1-hour) of the input price;
- a cache-read multiplier that differs by model (0.1x for most, lower for some);
- a 1.1x multiplier when `inference_geo` pins US-only inference;
- a 50% Batch API discount;
- a model (Haiku 5.5) priced by prompt length, where a prompt over 100,000 tokens pays higher rates and the prompt length counts cache reads and writes;
- per-use charges for server-side tools;
- a tokenizer introduced with Claude 4.7 that yields about 30% more tokens for the same text, so token counts do not transfer between models ([token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting)).

A single "input and output price" cannot carry this, so the table is dimensional.

```yaml
# prices.yaml (illustrative numbers; the file ships empty of real prices except a dated seed)
version_note: "seeded from vendor pages on 2026-12-15"
currency: USD
unit: nano_usd_per_token            # integer; $3 per million tokens = 3000
models:
  - provider: anthropic
    id: claude-sonnet-4-6           # the id the agent may request
    serving_ids: [claude-sonnet-4-6]   # ids the response may report; anything else is a mismatch
    kind: chat
    max_output_tokens: 64000        # provider cap
    output_bound_enforced: true     # adapter proof that max_tokens is a hard cap (see below)
    output_covers_reasoning: true   # thinking tokens count toward max_tokens
    prompt_cap: { tokens: 60000, count_source: provider_count, factor: 1.10, bytes_fallback_tokens_per_byte: 1.0 }   # largest prompt the platform sends to this model (§1.5)
    tiers:                          # first tier whose max_prompt_tokens >= prompt tokens applies
      - { max_prompt_tokens: null, input: 3000, output: 15000, cache_write_5m: 3750,
          cache_write_1h: 6000, cache_read: 300 }
    modifiers: { geo_us_only: 1.10, batch: 0.50, fast_mode: null }   # null: not allowed by this table
    per_use: {}                     # e.g. server-tool charges; empty means none permitted
  - provider: openai-compatible
    id: text-embedding-3-small
    kind: embedding
    max_input_tokens: 8191
    tiers: [ { max_prompt_tokens: null, embedding_input: 20 } ]
valid_as_of: 2026-12-15
source_urls: [ ... ]
```

Rules:

1. **Refusal.** A model or embedding model not in the table is refused at three points: `pukumahi deploy` (configuration validation), Harness start, and call time (the call is not sent; the Run stops with stop reason `error` and detail `unpriced_model`). There is no default price and no "zero because unknown".
2. **Serving model.** The attempt records the model the response reports. If it is not in `serving_ids`, settlement uses the requested model's row at the highest tier and raises `pukumahi_budget_price_mismatch_total`. If the provider supports a mid-stream server-side fallback to another model (the streaming docs describe one, [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming)), the adapter does not enable it unless the table prices every possible serving model; the worst case of a call then uses the highest price among them.
3. **Worst case of one call** uses the worst-case rate per token across the categories a request could incur: `max(input, cache_write for the configured cache_ttl)` for every prompt token up to `prompt_cap.tokens`, at the highest tier that cap reaches, plus `max_tokens` at the output rate, times modifiers that are configured on. The cache TTL is configured per source and defaults to 5 minutes. This is the charge for an unknown outcome and the unit of the overshoot bound (§1.5).
4. **Output bound proof.** A model is usable under a Budget only if its adapter declares `output_bound_enforced: true`. For Anthropic, `max_tokens` is the hard limit and thinking tokens count toward it ([extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)). For OpenAI, the reasoning guide's example treats running out of reasoning as hitting `max_output_tokens` ([reasoning](https://platform.openai.com/docs/guides/reasoning.md)). An OpenAI-compatible server that ignores the limit, or whose limit excludes hidden reasoning, does not get the flag and is refused for budgeted work.
5. **Missing usage is unknown, not zero.** An OpenAI-compatible stream only reports usage when `stream_options.include_usage` is set ([chat completions](https://platform.openai.com/docs/api-reference/chat/create)); the adapter always sets it. A completed response without a usage block is treated as an unknown outcome (§1.4).
6. **Versions.** Each attempt pins the `price_version` current when it opens. A new version affects only new attempts. Versions are history: a row is never changed or removed, because attempts reference it for the life of their Session. Which version is current is the agent's `deploy_current` row of kind `prices` ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)), set only by `pukumahi deploy` registration. A restore or import brings back every version with its ID and leaves the pointer to the next registration ([data-platform.md](data-platform.md#14-provisioning-by-pukumahi-deploy)), so a bundle's old prices are never silently current and no attempt's reference dangles; no attempt opens before registration, because the agent is not active. `pukumahi deploy` records the seed's `valid_as_of`; `pukumahi_price_table_age_seconds` drives an alert at 90 days, because vendors change prices and multipliers per model.
7. **Money type.** Integer nano-dollars (1e-9 USD). Cost of a line is `ceil(tokens * nano_usd_per_token * modifier)`, rounding up, so rounding can only overstate.
8. **Operator ceilings.** `grants.yaml` may carry `budget_ceilings` that clamp the values in `agent.yaml`. The effective limit is the minimum, so an Application cannot raise its own Budget.

### 1.3 Data model (per agent database)

Indicative DDL; the data-service owner finalises names and types. Every row is written only through data-service operations (TD-5), never by the Harness directly.

```sql
price_versions(id, content_sha256 unique, loaded_at, loaded_by, valid_as_of, body jsonb);

budget_scopes(
  scope_kind text,                     -- 'run' | 'job'
  scope_id   text,                     -- the run_id or the Memory job id
  limit_nusd bigint,
  spent_nusd bigint default 0,         -- includes estimated charges
  estimated_nusd bigint default 0,     -- portion of spent that is estimated
  open_attempt_id uuid null,           -- the scope's one open attempt (§1.5)
  primary key (scope_kind, scope_id));

attempts(
  attempt_id uuid primary key,         -- minted by the Harness; also the idempotency key; unique across all time
  call_id uuid,                        -- the logical call this attempt belongs to
  attempt_no int,
  purpose text,                        -- run_turn | compaction | evaluator | extraction
                                       -- | embed_recall | embed_maintenance | embed_backfill
  run_id uuid null, work_item_id uuid null, job_id text null, source_run_id uuid null,
  incarnation_id uuid, claim_epoch bigint null,
  provider text, model_requested text, model_served text null,
  price_version int references price_versions,
  max_tokens int,                      -- sent as the request's max_tokens
  worst_case_nusd bigint,              -- charged if the outcome is unknown (§1.2 rule 3)
  state text,                          -- see §1.4
  opened_at timestamptz, settled_at timestamptz null,
  usage jsonb null,                    -- as reported by the provider
  charged_nusd bigint null, estimated bool default false,
  provider_request_id text null, outcome text null);
```

`attempts` is one unpartitioned table with the global primary key `attempt_id` (the idempotency key of §1.5 must be unique across all time). Rows are retained with their Session; v1 has no purge and no rollup.

### 1.4 Attempt state machine

Every model call and embedding call is one or more **attempts**. `purpose` names the caller, so every billable call has a record. An attempt is opened durably before any byte is written, so a crash cannot hide a call that may have been billed. Opening holds no money: the scope row changes only when the attempt settles.

```mermaid
stateDiagram-v2
    [*] --> open: open (durable, before bytes are written)
    open --> released: Harness proves nothing was sent, or a whitelisted unbilled error
    open --> settled: complete response with usage
    open --> settled_estimated: unknown outcome, owner dead, or timeout
    released --> [*]
    settled --> [*]
    settled_estimated --> [*]
```

There is no separate "sent" state. `open` already means "may have been sent": a crash between open and send costs one phantom charge at its worst case.

**Transitions are compare-and-set** on `state` inside the transaction, keyed by `attempt_id`, so replays are no-ops:

| From | Event | To | Charge |
|---|---|---|---|
| `open` | Complete response with usage | `settled` | Actual cost from usage under the pinned price version |
| `open` | Request body not fully written (DNS, connect or TLS failure before the first byte flushed), or an HTTP status in the adapter's `unbilled_statuses` (default 400, 401, 403, 404, 413, 422, 429) with a parsed error body, received before any stream event | `released` | 0 |
| `open` | Anything else: timeout, connection reset after the body was written, 5xx or 529, stream broken mid-way, response without usage, owner incarnation ended | `settled_estimated` | `min(worst_case_nusd, bound from observed partial usage)`, see below |

*Partial observation.* If a stream delivered `message_start` (which carries input usage, per the [streaming docs](https://platform.claude.com/docs/en/build-with-claude/streaming)) but broke before the final `message_delta`, the estimated charge is the actual input cost plus the output cost at `max_tokens`, which is at most the worst case. Without any usage observation it is the full worst case. The statuses treated as unbilled are a policy of the adapter, not a provider guarantee `[UNVERIFIED]`.

### 1.5 Charging at settlement, the stop rule and the one-call bound

**Opening an attempt.** One data-service operation, `POST /v1/budget/attempts`, in one transaction. Inputs: `attempt_id`, `purpose`, `model`, the owner (`incarnation_id`, `claim_epoch`), the scope, the requested output limit.

1. **Fence.** Verify the incarnation and, for Run-scoped calls, the claim epoch (409 on mismatch).
2. **Idempotency.** If `attempt_id` exists, return its stored record unchanged.
3. **Price.** Select the current `price_version`; refuse an unpriced model (`unpriced_model`) or an adapter without `output_bound_enforced`.
4. **Stop rule.** Read the scope row `FOR UPDATE`. If `spent_nusd >= limit_nusd`, refuse with `budget_exhausted(scope)`; the Run stops with stop reason `budget`.
5. **One open attempt per scope.** If `open_attempt_id` is set, answer `409 attempt_open` without opening; the Harness waits and retries the open (a call's own timeout bounds the wait). A call therefore starts only after the scope's previous attempt has settled or been released, whatever the caller's concurrency (two concurrent `recall` embeddings in one Run run one after the other).
6. **Open.** `max_tokens = min(requested, call.max_output_tokens, model.max_output_tokens)`. Compute `worst_case_nusd` (§1.2 rule 3), insert the attempt in `open`, set the scope's `open_attempt_id`, commit. Return `{price_version, max_tokens}`. The Harness sets the request's `max_tokens` (and any thinking budget, which must be below it) to that value, so the provider cannot bill more output than `max_tokens`.

The row lock lasts only for the transaction; nothing is held while the call is in flight except `open_attempt_id`, which settlement, release and takeover (§1.9) clear in the same transaction that closes the attempt. Settlement still changes `spent_nusd` only when the attempt settles.

**Charging.** A call is charged when it settles (§1.6), together with its Session entry. The response that crosses the limit is kept; its tool calls run as usual, and the Run stops at its next model call.

**One-call bound.** A call opens only while `spent < limit`, and only one attempt per scope is open at a time, so no second call can open against the same spend. A call is charged at most its worst case, so spend ends below `limit + worst_case`. An unknown outcome is settled at its worst case before the next attempt opens (in the same process on a timeout, in the takeover transaction after a crash, §1.9), so a retry is one more call, never an unaccounted one.

**Worked example** (the prices of §1.2: input 3,000 nano-USD per token, 5-minute cache write 3,750, output 15,000; the §1.12 numbers). The worst-case rate per prompt token is the larger of input and cache write, 3,750. Prompt cap 60,000 tokens costs 225,000,000 at most; `max_tokens` 8,192 costs 122,880,000 at most; one call is at most 347,880,000 nano-USD ($0.348). A Run with `max_cost_usd` $1.00 and $0.95 spent opens one more call; if that call is charged its worst case, spend is $1.298 and the next call is refused. A Run with a $1.00 limit therefore costs less than $1.348.

**Prompt cap.** The worst case assumes the prompt does not exceed `prompt_cap.tokens`; the Context policy fits every prompt to it (compaction runs before the cap is reached). The Harness counts per adapter:

- *Provider count when available.* Anthropic's token-counting endpoint is free but rate-limited (5,000 requests per minute on the Start tier), is specific to the model (tokenizers differ), and is an estimate ([token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting)). Use `count * factor` with `factor >= 1.10` from the price table.
- *Incremental.* After the first turn of a Run, `count = previous actual prompt tokens (input + cache reads + cache writes) + delta_bytes * bytes_fallback_tokens_per_byte`, with a full recount at Run start and after each compaction or Context reset. The previous response's usage is exact for the prefix.
- *Fallback when counting is unavailable.* One token per UTF-8 byte of text (deliberately loose) plus the per-item maximum for images and documents from the price table. A loose count compacts earlier; it never disables the guarantee.
- *Verification.* At settlement, `actual_prompt_tokens > prompt_cap.tokens` increments `pukumahi_budget_bound_violation_total`, charges the actual (which may exceed the worst case), and alerts. The one-call bound holds up to such violations, which are therefore measured and alerted rather than assumed away.

**Output cap.** `call.max_output_tokens` (default 8,192) is the default `max_tokens`, so one call's output cost is bounded regardless of the Run's remaining Budget.

### 1.6 Settlement, unknown outcomes and idempotency

Settlement is carried by the data-service operation that already commits the model-call Session entry: `POST /v1/runs/{id}/entries` with a `settle` section (TD-5). The spend row and the Session entry therefore commit together (requirements §6 atomicity). Memory upkeep and embedding calls settle through `POST /v1/budget/attempts/{id}/settle`.

- **Idempotent.** `settle` is a compare-and-set from `open`. A replay after a retry, a crash or recovery returns the stored result.
- **Charge application.** On settlement the scope row's `spent_nusd` goes up by the charge. `estimated_nusd` goes up for estimated charges and down again on correction.
- **Unknown stays charged.** An unknown outcome never turns into available money. A response that arrives after the attempt settled as estimated is discarded and changes nothing.

### 1.7 Retries are Harness-owned

Both official Python SDKs retry by default: `DEFAULT_MAX_RETRIES = 2` in [anthropic-sdk-python](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_constants.py) and in [openai-python](https://github.com/openai/openai-python/blob/main/src/openai/_constants.py). Adapters construct clients with `max_retries=0`, so no network attempt exists that the attempt record did not see.

- Each network try is its own attempt (`attempt_no` increments, a new `attempt_id`, a new `open` record). A retry after an unknown attempt opens again while the first stays charged at its worst case.
- Retry policy per logical call: at most 3 attempts; exponential backoff with jitter.
- **429.** A 429 is `released` (unbilled whitelist) and does not count against the unknown breaker. The Harness honours `retry-after` with bounded backoff: it waits `retry-after` when that is at most 60 s. A longer value, or a 429 without `retry-after`, fails the call without retry. The provider's spend-cap 429 never carries `retry-after` and is recognised by `error.details.error_code = enforced_spend_limit_reached` ([rate limits](https://platform.claude.com/docs/en/api/rate-limits)); it is counted as `kind="spend_cap"` and alerts (§6.4). When retries are exhausted the Run stops with stop reason `rate_limited`. Per-agent `max_concurrent_runs` bounds the load one agent can send.
- **Unknown-outcome circuit breaker.** After 3 `settled_estimated` attempts within 5 minutes for the same provider, the Harness stops issuing calls to that provider for 10 minutes and raises `pukumahi_budget_provider_breaker_open`. Work items that need the model go back to `resumable` with `not_before` set to the end of the pause, rather than burning Budget on phantom charges during an outage; nothing is Parked and no Human request is raised.
- Compaction, evaluator and extraction calls use the same path and the same limits.

### 1.8 Provider keys and limits

Each agent uses its own provider workspace or project key, delivered to its Harness as a secret by `pukumahi deploy` and used over the broker tunnel (end-to-end TLS; the broker never sees prompts or the key). A per-agent key gives two things: spend and rate attribution in the provider's own usage views, which is how an operator checks a suspected leak (§3.8), and per-workspace or per-project rate and spend limits set provider-side in the console. It does **not** isolate agents from one another at the organization level: organization-level limits are shared by every key under the account, so one agent's burst can throttle the others. There is no platform-level limiter, queue or fair-share, and no limiter configuration. `pukumahi deploy` refuses two agents configured with the same provider key and, where the provider's API reveals a key's workspace or project, two agents on the same one.

Aggregate demand at the stated workload is 2.3 calls a second on average across 20 agents (§1.12). The operator sizes each workspace's limits against its agent's share and keeps the per-workspace limits summing below the organization limit, so that no agent can exhaust the organization's allowance for the others.

### 1.9 Dead owners, takeover and recovery

With process-incarnation ownership (§0.2) the settlement of dead-owner attempts is part of the takeover transaction:

1. A new incarnation registers.
2. In the same transaction, every attempt of every earlier incarnation in `open` becomes `settled_estimated` at its worst case (or at the partial-observation bound, if the Harness recorded one), the scope rows are adjusted and their `open_attempt_id` cleared. A call interrupted by a crash is therefore charged at its worst case during recovery.
3. A clean shutdown first settles its own attempts, so a clean retire leaves no estimated charges.

No timer and no expiry sweep exist. A stuck-but-alive incarnation keeps its open attempts until a successor registers, which is the same event that fences it. A response that arrives after takeover is discarded: the old process is fenced and cannot write, and a late *provider* response to a lost connection is never read, so those charges stay estimated.

### 1.10 Embedding calls

The embedding model has a `kind: embedding` row with `embedding_input` rates and `max_input_tokens`. An embedding attempt has no output, so its worst case is its input tokens (at most `max_input_tokens`) times the rate. Text beyond `max_input_tokens` is chunked or truncated deterministically before the call.

- Recall queries are charged to the Run (`embed_recall`); new-Fact embedding to the Memory job's scope (`embed_maintenance`).
- **Backfill** after enabling the semantic channel or switching the embedding model is charged to its job scope (`embed_backfill`). The semantic channel stays off until backfill completes; `/status` and `pukumahi_memory_channel_enabled{channel="semantic"}` show it.
- **Second-vendor data flow.** Embedding sends the text of Facts and queries to the embedding endpoint, which may be another vendor from the chat model. That content leaves the deletion boundary exactly as provider calls do ("data already sent to providers" is an erasure exclusion). The embedding provider is named explicitly in the agent configuration ([architecture.md](../architecture.md)).

### 1.11 Failure handling

| Failure | Behaviour |
|---|---|
| Data service unreachable when opening an attempt | No call is sent. The Run pauses within the outage window (§2.6). A call is never sent without a durable `open` attempt |
| Data service unreachable at settle time | The Harness holds the settlement in memory and retries with the same idempotency key within the window. If the Harness dies first, recovery settles the attempt as estimated |
| Attempt opened, process killed before sending | Settled as estimated at its worst case on takeover |
| Provider returns usage inconsistent with the bound | `pukumahi_budget_bound_violation_total`, charge actual, alert |
| Price table replaced mid-Run | New version affects new attempts only; open attempts keep theirs |
| Clock change | All timestamps come from the database clock (TD-16) |

### 1.12 Capacity-derived defaults

Derived values are arithmetic on the stated ones; anything depending on call latency or model prices is marked `[INFERENCE]`.

| Quantity | Value | Derivation |
|---|---|---|
| Runs per agent per day | 500 | Stated |
| Model calls per Run | about 20 | Stated |
| Model calls per agent per day | 10,000 | 500 x 20 |
| Concurrent Runs per agent | 4 | `max_concurrent_runs` |
| Trigger bursts per agent | 10 a second | Stated; 600 Work items per minute of burst (queueing and overload rejection at intake belong to the intake spec) |
| Agents per platform | 20 | Stated |
| Model calls per platform per day | 200,000 | 20 x 10,000 |
| Mean platform call rate | 2.3 a second (139 a minute) | 200,000 / 86,400 |
| Mean spend per call at the assumed price | about $0.0105 `[INFERENCE]` | 10,000 cached input tokens (300 nano-USD) and 500 output tokens (15,000) at the Sonnet-class prices of §1.2 |
| Mean spend per Run at the assumed price | about $0.21 `[INFERENCE]` | 20 x $0.0105 |
| Spend per agent per day | about $105 `[INFERENCE]` | 10,000 x $0.0105, or 500 x $0.21 |
| Spend per platform per day | about $2,100 `[INFERENCE]` | 20 x $105 |
| Session bytes per agent per day | 25 to 250 MB | 500 Runs x the 50 to 500 KB per Run in requirements §2 |
| Session bytes per platform per year | 0.18 to 1.8 TB | 20 agents x the above x 365; request payloads (§6.8) come on top |

**Default `run.max_cost_usd` is $1.00.** A Run stops when its spend reaches the limit, so the limit sits above what a normal Run needs, and the most a Run can be charged is the limit plus one call's worst case. The arithmetic, at the prices of §1.2 and the prompt cap of §1.5:

| Term | Value |
|---|---|
| Mean Run | $0.21 |
| Default limit (about 4.8 x the mean Run, so long Runs finish) | **$1.00** |
| One call's worst case: 60,000 prompt tokens x 3,750 nano-USD (the 5-minute cache write exceeds the input rate) | $0.225 |
| plus `call.max_output_tokens` 8,192 x 15,000 nano-USD | $0.123 |
| One call's worst case | $0.348 |
| Most a Run can be charged: limit plus one call's worst case | **below $1.348** |

Other defaults: `run.max_turns: 40` (twice the mean number of calls); `run.max_minutes: 30`; `call.max_output_tokens: 8192`; `budgets.memory.job_max_cost_usd: 0.25`. They are example defaults the operator tunes.

**What the absence of a daily cap means at this workload.** The per-Run cap and the provider-side workspace limits (§1.8) bound spend: an agent at the stated workload costs about $105 a day and twenty agents about $2,100 `[INFERENCE]`. An operator who needs a hard daily cap today sets a spend limit on the agent's provider workspace.

### 1.13 Later: daily Budget

Not in v1, built when an operator asks for a daily cap: an agent-day scope per local day in the agent's time zone, charged atomically with the Run scope; **per-call reservation** (holding a call's worst case against the scope before it starts, with `max_tokens` derived from the remaining Budget), which is what makes a daily cap hard instead of overshooting by a call; day-boundary rules (an attempt keeps the day it opened in); the Memory-upkeep floor with its release time and temporary boost; reconciliation of estimated charges against the provider's usage report (needs an Admin key and the per-agent keys of §1.8; the report aggregates by bucket, model and key, not per request); the restore rule that zeroes the restored day's remaining Budget; and the daily metrics and alerts. v1 carries no `local_day`, no `timezone` and no daily metric.

### 1.14 No-progress guard and schedule suspension

`budgets.no_progress.failed_runs_pause_after` (default 3) counts consecutive Runs of one schedule that end with an Outcome of kind `failed` for a reason attributable to the Run: stop reason `error`, `budget` or `no_progress` (the Run reached `max_turns` or `max_minutes` without finishing). Failures that say nothing about the schedule neither count nor reset the count: `erased`, operator cancels, queue-TTL expiry, `rate_limited` (provider 429 exhaustion), `data_unavailable` and `runner_lost`. A Run that ends with any other Outcome resets the count; skipped and deferred fires do not change it.

When the count reaches the limit, one data-service transaction suspends the schedule and writes the alert. A suspended schedule fires nothing and queues nothing. The alert is an operator `alert` event (`schedule.suspended`: agent, schedule id, the count, the last failed Work item id and the command `pukumahi schedule resume <id>`) delivered through the agent's `events` callbacks like `AoHumanRequestExpiredDeny` (§6.4), plus `pukumahi_schedule_suspended{schedule}` = 1 and the `AoScheduleSuspended` alert. No Human request is raised: a suspension has no Run and no tool call to resolve.

`pukumahi schedule resume <id>` (role `admin`, audited) clears the suspension and the count. The next fire is the next cron occurrence after the resume; fires that fell due while suspended are not made up.

**Erasure alert events.** An erasure is platform-wide and `events` callbacks belong to one agent, so the three erasure events are defined here once, beside `schedule.suspended`. Each is an operator `alert` event delivered like it. None carries the subject, an alias or any hit text.

| Event | Written when | Payload | `events` callbacks that receive it |
|---|---|---|---|
| `erasure.review_ready` | A pass's scan has finished on every agent and its review is open | erasure ID, pass number, hit count per agent | Agents with at least one hit in the pass |
| `erasure.agent_held` | An agent's hold transaction commits ([data-platform.md §6.2](data-platform.md#62-protocol) step 4) | erasure ID, agent, pass number | That agent |
| `erasure.complete` | The finalising commit | erasure ID, status (`complete` or `cancelled`), agents reported `done_with_exclusions` | Every agent that was held in any pass |

`erasure.agent_held` is written in the hold transaction. The other two are written by the erasure coordinator after the state change commits and are retried until written; none is re-sent. An erasure that held no agent has no callback to receive `erasure.complete`, so the Prometheus path is the one that always reaches an operator: `pukumahi_erasure_events_total{event}` is incremented with each event and `AoErasureEvent` fires on any increase. A pass waits on a human review, so `pukumahi_erasure_review_waiting_seconds` (age of the open review, 0 when none) drives `AoErasureReviewWaiting`, which fires when a review has been open longer than 4 hours; a hold left open is covered by `pukumahi_erasure_hold_age` ([memory.md](memory.md)).

**Runtime state survives a deploy, restore and import.** A schedule's suspension, no-progress count and last fire live on the schedule's logical row. A restore or import clears only `enabled`, and registration sets it ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)), so a suspended schedule is still suspended after either.

## 2. Migrations and upgrades

### 2.1 Scope

Schema changes are **expand-only** and the HTTP API is **additive** until the first contract migration is designed (Later, §2.4). Under Topology A (§2.8) one data service migrates a database per agent. Replica rollouts are out of scope. What remains: compatibility in both directions, per-database failure isolation, and a drained Harness shutdown (owned by [execution.md](execution.md)).

### 2.2 Components and roles

| Component | Role | Rights |
|---|---|---|
| `pukumahi-data migrate` (one-shot job) | `agent_<A>_owner`, one connection per agent database | DDL, one database at a time. Run by `pukumahi deploy` over every registered agent database in turn (§2.8), never by the serving process |
| `data-service` (one for the platform) | `agent_<A>` per database | Data rights only; no DDL and no `CREATE`. One bounded psycopg pool per agent database ([data-platform.md §2.1](data-platform.md)) |

In Compose, the migration job is a service with `depends_on: { postgres: { condition: service_healthy } }`, and the data service depends on it with `condition: service_completed_successfully` (both in the [Compose specification](https://github.com/compose-spec/compose-spec/blob/main/spec.md)). The migration job takes a session advisory lock on its own connection. The request path keeps to transaction-scoped features and uses no `LISTEN` (its stream endpoints poll), so a pooler can be added later by configuration ([data-platform.md](data-platform.md)).

### 2.3 Migration files and the compatibility check

TD-4's forward-only runner stays. Every migration is an engine migration; the data service never executes Application code, and there are no Application migrations (a per-agent document store is Later, [data-platform.md §7](data-platform.md#7-application-document-store-later)). Each file declares in a header the service versions that need it:

```sql
-- pukumahi:transactional: true         -- false only when statements cannot run in a transaction block
-- pukumahi:requires-service: >=1.4.0   -- services at or above this version need this migration applied
```

`schema_migrations(id, checksum, requires_service, applied_at, runner_version)` records them. A checksum mismatch still refuses an edited file (TD-4).

**Allowed content (expand).** Additive and backwards-compatible: new tables, nullable columns, columns with constant defaults, new indexes on new or empty tables, `NOT VALID` constraints, new functions. Never a rename, drop, type change, or `NOT NULL` on existing data. A migration that is not additive is not accepted until contract migrations exist (§2.4).

**Locking facts** (PostgreSQL 18 documentation):

- `ADD COLUMN` with a non-volatile default does not rewrite the table; a volatile default, a stored generated column or an identity column rewrites it ([ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)).
- `ADD CONSTRAINT … NOT VALID` skips the scan; `VALIDATE CONSTRAINT` takes only `SHARE UPDATE EXCLUSIVE`.
- Every DDL statement sets `lock_timeout` (default 5 s) so a statement waiting for a lock fails fast instead of queueing behind a long transaction and blocking everyone behind it ([lock_timeout](https://www.postgresql.org/docs/18/runtime-config-client.html)); the migration is retried with backoff.

**Startup check.** A data service of version `V` reads `schema_migrations` (rows, not files) and starts only if every migration whose `requires-service` range contains `V` is applied. Because every applied migration is additive, an N-1 binary starts on a schema expanded by N, and an N binary refuses a schema that lacks its expand step. `V` also compares the extension versions in `pg_extension` against the ranges it declares (§2.9).

**API compatibility.** The `/v1` contract is additive within a major version. Responses may gain fields; clients ignore unknown response fields; the service ignores unknown request fields that are marked optional in its schema. `GET /v1/meta` returns `{service_version, api_level}`. A new Harness feature-gates a field behind the service's `api_level`, so a new Harness works against an N-1 service during a rollback. Removing or changing a field needs a new major version.

**Supported combinations:** data service in {N, N-1} with Harness in {N, N-1}, and the `pukumahi` CLI within one minor version. Anything else is refused at registration with a clear error.

### 2.4 Rollback, and what is Later

Roll back by redeploying the previous images (Harness first, then service, the reverse of the upgrade). The schema stays expanded and the old binaries run on it, so a rollback never needs a restore.

**Later**, built when the first migration needs it: contract migrations (drops, renames, `NOT NULL`) with their gates (backfill complete, a declared rollback floor, a recent backup); online steps with `CREATE INDEX CONCURRENTLY` and repair of interrupted builds; and a client-version table with a deprecation window.

### 2.5 Session tables are unpartitioned

In v1 `session_entries` and the other Session tables are ordinary unpartitioned tables. Each agent has its own database, so one table grows by 25 to 250 MB a day, 9 to 90 GB a year `[INFERENCE]` (§1.12); the byte quotas and `AoVolumeFreeLow` watch it ([data-platform.md §2.4](data-platform.md)). Partitioning is built when a measured table needs it.

### 2.6 Planned outage window and the incarnation model

A data-service restart during an upgrade is seconds long. The Harness treats any data-service unavailability (connect error, timeout, 5xx, or `503 maintenance` from a draining service) as a bounded **outage pause**:

| Phase | Duration | Harness behaviour |
|---|---|---|
| `paused` | Up to `outage_window` (default 15 minutes) | No new claims, no new model attempts (none can be opened), no new tool calls. Tool calls already running finish. Their journal completions and settlements are held in memory and retried with their original idempotency keys. The Run's wall-clock Budget is paused. Readiness reports `degraded` (§6.9) |
| `abandoned` | After the window | Runs stop with stop reason `data_unavailable`; the Harness stops waiting for tool calls still in flight and sweeps their slots ([execution.md §3.4](execution.md#34-fencing)), so their calls become `unknown` at recovery. The Harness stays up and registered and retries registration with backoff; it does not exit |
| `resumed` | When the service returns | The Harness re-exchanges its credential (tokens do not survive a data-service restart, below), checks that its incarnation is still current, posts held completions, and resumes through the normal recovery path |

- **Not a crash.** An outage never increments a Work item's crash count. Only an incarnation that ends uncleanly does (counting rules: [execution.md §5.2](execution.md)).
- **Window arithmetic.** Expand migrations and the data-service swap fit in seconds. `pukumahi deploy --plan` estimates any step that needs `ACCESS EXCLUSIVE` and refuses when it exceeds `outage_window - 5 minutes`.
- **JWT signing key.** The platform has one data service process, so it holds its signing key **in memory only**, generated at start. There is no key at rest. A restart invalidates outstanding access tokens and every Harness re-exchanges its credential, with a random delay of 0 to 10 seconds so twenty agents do not arrive at once. Replicas of the data service are not supported; introducing them requires shared signing keys ([data-platform.md §1.6](data-platform.md)).

### 2.7 Harness SIGTERM drain

The Harness drain is specified once, in [execution.md §3.5](execution.md) (clean shutdown: its shutdown timeout, its end state for Runs and the incarnation). Operations adds only the deployment relationship: the generated Compose file sets `stop_grace_period` above that timeout, as [execution.md §7](execution.md) gives, and `pukumahi deploy` validates it, because Docker sends `SIGKILL` when the grace period ends (the Compose default is 10 seconds, [Compose spec](https://github.com/compose-spec/compose-spec/blob/main/spec.md)).

**Data service on `SIGTERM`:** readiness 503; in-flight requests complete (up to 30 s); long-poll streams return 204 so clients repoll; the pools close; `stop_grace_period` 45 s. The Harness has no inbound port, so Trigger intake is solely the data service's.

### 2.8 One data service, many databases (Topology A)

- **The migration unit is a database.** `pukumahi-data migrate --all` visits the registered agent databases serially (heavy steps take the cluster slot of [data-platform.md §2.5](data-platform.md)). Each database has its own `schema_migrations` and advisory lock. A failure in one database does not stop the others; `pukumahi deploy --plan` reports per database.
- **Rollout.** (1) Expand every database. (2) Run `pukumahi-data migrate --check --all`: the startup check of the new data-service version against every database, as a dry run. (3) Refuse the swap unless all pass; `--exclude <agent>` swaps anyway and leaves that agent unavailable until fixed. (4) Swap the single data service: one brief outage for all agents (§2.6). (5) Upgrade Harnesses agent by agent inside the N/N-1 window.
- **Per-database startup check.** A database that fails the check (§2.3) is marked `schema_incompatible`: requests for that agent get 503, other agents are served, and `pukumahi_agent_database_state` and an alert show it. The service itself starts.
- `SET LOCAL` inside a transaction is used for `hnsw.iterative_scan` (§2.9).

### 2.9 Extensions and the Postgres version

- **Extension discipline.** `ALTER EXTENSION … UPDATE` is run **per database** after the extension binary on the server is upgraded, for pgvector ([pgvector upgrading](https://github.com/pgvector/pgvector#upgrading)) and `pg_textsearch` alike. It is an expand-time step recorded in `schema_migrations`; the startup check compares `pg_extension.extversion` with the range the service declares.
- **Behaviour changes in extension upgrades.** pgvector 1.0 enables iterative HNSW scans by default and documents a possible regression for queries with a distance filter ([upgrade notes](https://github.com/pgvector/pgvector#upgrade-notes)). The data service therefore sets `hnsw.iterative_scan` explicitly per transaction (`SET LOCAL`) instead of relying on defaults, so an extension upgrade cannot change retrieval behaviour silently.
- **Major Postgres upgrades** (`pg_upgrade` or dump/restore plus reindex) are not migrations and are not done by the runner. Under Topology A there is one server for every agent, so extension and major upgrades are platform events that involve all agents at once; the procedure belongs to [data-platform.md](data-platform.md). PostgreSQL 19 was released on 2026-11-19 (banner on the PostgreSQL documentation site); the statements in this document were verified against the 18 documentation and are `[UNVERIFIED]` for 19. The major version is chosen on its own merits (§10).

### 2.10 Rollout test requirement (until executed, this is the acceptance test)

The roadmap's "upgrade tests in both directions" (M7) means this sequence, run in CI against real Postgres and the real images:

1. Apply version N's expand migrations while N-1 data service and Harness run under the conformance suite and a synthetic load. Nothing fails.
2. Start N data service with the N-1 Harness; then N Harness.
3. Roll back: N-1 Harness, then N-1 data service, on the expanded schema. Nothing fails.
4. `SIGTERM` a Harness with an in-flight tool call and an in-flight model stream: the end state is the one [execution.md §3.5](execution.md) specifies, no `unknown` journal entry for a call that finishes inside the shutdown timeout, and one `settled_estimated` attempt when the stream is cancelled at the deadline.
5. Restart the data service during a Run: the Run pauses and resumes, with no crash count and no `unknown`.
6. Restart the Postgres container: the service reconnects; the Harness stays within the outage window.
7. With at least three agent databases, one deliberately left incompatible with the new data-service version: the data service starts, serves the other agents, and answers 503 `schema_incompatible` for the one.
8. Swap the platform data service with twenty Harnesses connected: all pause and resume within the outage window, and the burst of credential exchanges succeeds.

## 3. Identity, secrets and TLS

### 3.1 Scope

Compose is the first deployment. Every agent has its own credential, a Docker secret exchanged for short-lived tokens, each recording its issuing credential (§3.6). One data service serves the platform, so the credential registry lives in the platform's `pukumahi_control` database ([data-platform.md §4.2](data-platform.md#42-principals-and-credentials)): the service must resolve a credential to an agent before it can choose a database.

### 3.2 TLS boundary

**On a single Compose host there is no internal PKI and no internal TLS.** Connections between containers (Harness to data service, data service to Postgres, Harness and slots to the broker) run on the platform's Docker networks, isolated per agent and per role ([data-platform.md §1.3](data-platform.md), [trust-and-egress.md §5](trust-and-egress.md)), and are authenticated by token exchange (§3.6), not by certificates. Volume encryption is unchanged.

**TLS is required on every connection that crosses a host boundary:** every hop on Kubernetes, a remote Postgres, a remote data service, a remote OTLP collector, and provider and other egress traffic. Certificates for those hops come from the operator's own CA or the cluster's tooling and reach containers as secret files (§3.3). Clients verify the server certificate and host name (`sslmode=verify-full` for Postgres, `pg_hba.conf` accepting only `hostssl … scram-sha-256` on a remote server) and take an explicit CA bundle; the CA is never added to a container's system trust store. `pukumahi deploy` refuses a configuration that points a component at a remote Postgres, data service or collector without TLS settings.

### 3.3 Distribution of secrets in Compose

Two kinds of container receive secrets, and they are handled differently.

**Per-agent containers** (the agent's Harness) receive Compose secrets with `file:` sources, mounted at `/run/secrets/<name>` ([Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)). Two facts shape this, both from the Compose specification:

- A secret's `uid`, `gid` and `mode` are **not implemented** for file sources, because the bind mount does not allow uid remapping; the default mode is world-readable (0444) ([spec](https://github.com/compose-spec/compose-spec/blob/main/spec.md)). The permissions inside the container are the permissions of the host file.
- Compose bind-mounts a single file per secret. `[UNVERIFIED]` whether a replaced host file (new inode) is seen by a running container; therefore **rotation of a per-agent secret never relies on live replacement** (§3.4): the agent's Harness is recreated.

**Shared services** (`data-service`, `broker`, and the `pukumahi-data migrate` job) serve every agent, so their secret list must not change when an agent is added: a changed secret list recreates the container, which would drop every provider stream and token the service carries. Each shared service therefore mounts **one secrets directory** (a read-only bind mount of a host directory, for example `/run/pukumahi-secrets/`) instead of one Compose secret per file, and the platform's compose file never names a per-agent secret. The directory holds only that service's secrets: the data service's holds the agents' runtime Postgres role passwords and each agent's `agent_key`; the migration job's holds the owner passwords; the broker's holds effect credentials and callback signing secrets. `pukumahi deploy` of a new agent writes the agent's files into these directories (to a temporary name, then renamed, so a reader never sees a partial file) and asks the service to rescan its registry; the service loads the new files on that rescan and nothing is recreated. A replaced file is read on the next rescan in the same way. That a directory mount shows new and replaced files to a running container is verified by the runtime-attach spike P24, extended to an agent with new secrets ([data-platform.md §8](data-platform.md)); `pukumahi deploy` also confirms after the rescan that the service reports the new secret's fingerprint, and fails the deploy if it does not.

So `pukumahi deploy`:

1. writes each secret file on the host with mode 0400 and the owner set to the service's uid (it knows the uid from the image build argument) where it has the rights; otherwise it reports that the file is readable by any process in the container;
2. verifies after `up` (after the rescan, for a shared service) that each service can read its own files and cannot read others' (`docker compose exec` check as the service uid);
3. places each secret only in the container that needs it (§3.7);
4. keeps the tool runner and any untrusted code out of every container that holds a secret. The Harness container runs trusted Extension code and holds only its own runtime secret and its provider keys; the tool runner has no secrets, and effect credentials are in the broker only (§3.7).

### 3.4 Rotation by secret kind

| What | Procedure | Interruption |
|---|---|---|
| Per-agent runtime credential | `pukumahi secret rotate` with overlap (§3.6) | None |
| Provider key (per agent) | Create the new key in the provider console, replace the agent's secret file, recreate that agent's Harness container | That agent's Runs resume through the normal shutdown and recovery path |
| Postgres role passwords | `ALTER ROLE … PASSWORD`, write the new file into the service's secrets directory, `pukumahi deploy` triggers the registry rescan | That agent's database pool reconnects; no container is recreated |
| Callback signing secrets | `pukumahi callbacks rotate`, 24 h overlap ([orchestration-and-operators.md](orchestration-and-operators.md)); the broker rescans its directory | None |
| Operator-supplied TLS certificates (hops that cross hosts) | Replace the files and recreate the container. Postgres reads its SSL files at start and on reload ([SSL setup](https://www.postgresql.org/docs/18/ssl-tcp.html)): write the new files in place (same inode), then `SELECT pg_reload_conf()` | None if the reload works; otherwise a recreate |
| Data-service JWT signing key | None; in memory (§2.6) | One re-exchange |
| `agent_key` | None: it is never rotated, because every stored keyed hash would stop matching (§3.7) | None |

### 3.5 Expiry visibility

Expiry of an operator-supplied certificate is a silent outage unless something watches it. Every process that loads a certificate exports `pukumahi_tls_certificate_not_after_timestamp_seconds{role,subject}`, where `role` is `server` (its own leaf), `trust_anchor` (each CA in its bundle) or `peer` (the certificate seen in the last successful handshake). Alerts (§6.4): a leaf under 21 days is a warning and under 7 days critical; a CA under 180 days warns.

### 3.6 Per-agent credentials: tokens, revocation, audit

The credential registry (`agent_credentials`) and `auth_events` are tables in `pukumahi_control`, defined once in [data-platform.md §4.2](data-platform.md#42-principals-and-credentials). A credential's state is `pending`, `active`, `retiring` or `revoked`, and it carries a generation, `activate_at`, `not_after` and the revocation fields. `auth_events` is append-only; its `result` is `issued`, `denied_unknown`, `denied_revoked`, `denied_expired` or `rate_limited`.

- **Generation.** `pukumahi deploy` creates the secret with 256 random bits and stores only its SHA-256. A secret with this entropy needs no slow hash.
- **Token.** `POST /v1/auth/token` presents the secret. The 15-minute JWT (TD-8) carries `sub` (the agent, or the service principal for a `service` credential), `kind`, `cid` (credential id), `gen` (generation), `rg` (the agent's revocation generation), `inc` (incarnation id, runtime tokens only), `jti`, `exp`, `aud=pukumahi-data`. An operator token carries only `sub`, `aud`, `jti`, `exp` and `kid` (§3.6a). It carries identity only; grants are evaluated per request.
- **Bound to the credential, checked per request.** Every request verifies signature and expiry, then looks up `cid` in the in-memory credential table and requires state `active` or `retiring` and an unchanged `gen`. The table is the single process's own cache of `agent_credentials` and is updated synchronously by the same operations that change a credential, so revocation takes effect on the next request, with no cache delay. This holds for the Kubernetes provider later: the token binds to the workload identity's credential record.
- **Revocation.** `pukumahi secret revoke <credential_id> --reason …` (operator API): the event is written to the security ledger outside the database **before** the revocation commits ([data-platform.md §5](data-platform.md)), so a restore cannot resurrect the credential; then state becomes `revoked` in the same transaction as the audit row. All its tokens fail on their next request with 401 `credential_revoked`. A Harness holding a revoked credential cannot continue; revoke it only after the replacement is distributed, except under compromise.
- **Rotation with overlap.** `pukumahi secret rotate`: create credential B for the same principal as `pending`; `pukumahi deploy` delivers it (recreating the Harness container with the new secret file); on B's first successful exchange B becomes `active` and A becomes `retiring` with `not_after = now + overlap` (default 24 hours); A turns `revoked` when `not_after` passes (evaluated at request time, so no timer). Both are accepted during the overlap only. Ownership follows the principal, not the credential (§3.6a item 7).
- **Audit.** Every exchange, success or failure, is an append-only `auth_events` row; the rows are not hash-chained (only the security ledger outside the databases is, [data-platform.md §5](data-platform.md)). Steady state is about 100 exchanges a day per agent.
- **Rate limits.** At most 10 failed exchanges per minute per source, and 60 successful exchanges per credential per hour; beyond that, `rate_limited` and `pukumahi_auth_denied_total{reason}` alerts. A normal Harness exchanges about 4 times an hour.
- **Identity of the process.** The incarnation id is minted by the data service at registration (not self-declared), as §0.2 assumes.
- **Operator principals and service credentials** are separate kinds with different rules (§3.6a).

### 3.6a Operator principals and service credentials

The credential kinds (`runtime`, `operator`, `service`, `internal`), who holds each and what it may hold are in the one table of [data-platform.md §3.1](data-platform.md#31-credential-kinds-and-listeners). The principal, role and credential schema is defined once in [data-platform.md §4.2](data-platform.md#42-principals-and-credentials); operations adds only the audit table and the rules it enforces:

```sql
operator_events(id, at, principal_id null, credential_id null, auth_method text, key_id text null,
                action text, agent text null, target text null, result text);   -- append-only
```

`operator_events` is a platform-level table in `pukumahi_control`.

1. **Individuals only.** One principal per person; shared and group principals do not exist. A person authenticates with an Ed25519 key pair: `pukumahi keygen` creates it on the person's machine, an `admin` registers the public key with the principal (`pukumahi operator add`), and the CLI obtains each 15-minute access token (§3.6) by sending one signed login assertion to the operator listener; the server accepts it within ±60 s of its `issued_at` and answers with the token (the operator listener's only tokenless routes are this login and `GET /v1/operator/platform`, which returns the platform ID and listener name for the CLI's first-use pinning; no challenge round trip, no stored secret, no database row, no longer-lived operator token). The token's claims are `sub`, `aud`, `jti`, `exp` and `kid` (the key ID), and every request checks the principal's state and that the key is still registered, so removing a key takes effect at once: its tokens are refused on the next request and no new token is issued. After a lost key an admin registers a new one; `pukumahi deploy` registers the bootstrap admin's key. `pukumahi deploy` is run by an `admin` principal with their own key; there is no deploy credential, and unattended deploy from CI is Later. The commands, the assertion and token handling are owned by [orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens), and a non-admin token cannot change roles. Every approval, denial, redaction, deletion, erasure, tool declaration, secret operation and view records `principal_id`, `auth_method` and the key ID. SSO is Later.
2. **Three fixed roles:** `viewer`, `approver`, `admin` ([orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles) lists the rights of each). There are no custom roles and no parameterised rights. `viewer` covers `pukumahi inspect` (§6.8) and status. Erasure requires `admin`, and the platform-level rights listed in data-platform.md belong to `admin`. Redaction and `pukumahi delete --session` hold the agent and cancel its Runs, so both accept `--plan` (list the Runs they would cancel and change nothing) and otherwise print that list and ask for confirmation ([memory.md](memory.md)). Each role grant carries an agent scope; a principal outside an agent's scope receives 404 for it.
3. **Service credentials can never approve.** This is enforced in code, not configuration. Human-only capabilities are issued only on tokens of kind `operator`. Creating a service credential with a human-only right is rejected, and a request with a service or runtime token on a human-only route returns 403 `principal_required` and is audited. No administrator setting changes this. Service credentials cannot approve, deny, answer, redact, delete, erase, register a callback, declare tools, administer secrets, or use `pukumahi inspect`.
4. **Approvals are by people.** In v1 approve and answer are `operator`-token routes used only through `pukumahi approve` and `pukumahi answer`; `pukumahi inspect` is read-only (§6.8). There is no relay and no third-party approval path. The orchestrator receives a `human_request.opened` event, delivered like other events, and tells the person; the event carries the request ID and the `pukumahi approve <id>` or `pukumahi answer <id>` command, and the person reads and decides with the CLI, authenticating at the data service as themselves; the request is rendered from the stored Session entry ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)). `always_allow` is an `admin` operator-API call, never offered for skill-install or Objective approvals. A web viewer with an approval page, login and CSRF design is Later.
5. **Lifecycle.** A principal is `active` or `disabled`. Disabling is the immediate cut-off for every key: the principal's state is checked on every request ([data-platform.md §4.3](data-platform.md#43-tokens-binding-and-revocation)), so its tokens are refused on the next request and no new token is issued. Removing one key cuts off the tokens signed with it at once (item 1). Offboarding is: disable, then review `operator_events`. Service credentials follow the §3.6 states, are created by an admin, and are rotated at least every 90 days.
6. **Audit.** Every principal action, denial included, is an append-only `operator_events` row (not hash-chained; only the security ledger outside the databases is, [data-platform.md §5](data-platform.md)). `pukumahi inspect` reads are audited before they are served (§6.8).
7. **Orchestrator credentials.** One `service` principal per integration and per agent (a service principal is bound to exactly one `agent_id`), with the smallest set of rights; one principal may hold both intake and result rights. Its credentials rotate (§3.6): a rotation issues a new credential for the same principal. Correlation bindings, own-work cancellation and `results.read:own` are by principal, so they survive rotation, a park and a router restart; each record also keeps the issuing credential ID for audit ([orchestration-and-operators.md §2.5](orchestration-and-operators.md#25-correlation-and-dedup)). A Trigger submitted with a service credential is always `external`: one agent's Result reaches the next as ordinary external content ([orchestration-and-operators.md §6](orchestration-and-operators.md)), and nothing an orchestrator carries can raise trust.

### 3.7 Secret inventory (what `pukumahi deploy` creates and who holds it)

| Secret | Created by | Held by | Where | Rotation | Revocation effect |
|---|---|---|---|---|---|
| Per-agent runtime credential | `pukumahi deploy` | Harness | Docker secret `/run/secrets/pukumahi_agent_secret` | At most 180 days; at once on suspicion | Harness cannot exchange; tokens die |
| Provider API key (one per agent, §1.8) | Operator, through `pukumahi deploy` | Harness | Docker secret in the agent's Harness container; reaches the provider through the broker tunnel, which never sees it | Per provider policy (§3.4) | Model calls fail; Budget unaffected |
| Embedding provider key | Operator, through `pukumahi deploy` | Harness | As above | As above | Semantic channel off |
| Effect credentials: git, registry, Slack, other API | Operator | `broker` only | The broker's secrets directory (§3.3), never mounted elsewhere; records in `egress.yaml` ([trust-and-egress.md §2.3](trust-and-egress.md#23-the-allowlist-format)) | Per provider policy | The effect fails; neither the Harness nor a runner ever held it |
| Callback signing secrets | `pukumahi callbacks create` | `broker` (delivery module) | The broker's secrets directory | `pukumahi callbacks rotate`, 24 h overlap | Deliveries fail 401 until the receiver is updated |
| Callback header credentials | Operator | `broker` | Records in `egress.yaml` | Per receiver | Delivery fails |
| Operator private key | `pukumahi keygen`, on the operator's machine | Individual operators | The operator's keychain or a `0600` file; only the public key is registered ([orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)) | The operator generates a new key; an admin registers it | Key removed; its tokens are refused on the next request and no new tokens are issued |
| `service` credentials (of a service principal) | An administrator | The integration | Operator-held | At most 90 days; each rotation issues a new credential for the same principal (§3.6a item 7) | The integration loses access; a service credential could not approve in any case |
| Postgres owner and runtime passwords (per agent) | `pukumahi deploy` | Owner passwords: `pukumahi-data migrate`. Runtime passwords: data service | The migration job's and the data service's secrets directories (§3.3); `scram-sha-256` | `ALTER ROLE … PASSWORD` plus a registry rescan | Service or migration cannot connect |
| Ledger key and other platform key material | See [data-platform.md §4.4](data-platform.md) | | | | |
| `agent_key` (per-agent HMAC key for correlation IDs, fingerprints and session and thread-scope keys) | `pukumahi deploy`, 256 random bits at agent registration, and never again: a registered agent whose key file is missing is an error, not a reason to generate a key | Data service only | The data service's secrets directory (§3.3); the key itself is in no database, backup bundle, Harness or broker | Not rotated in v1: every stored keyed hash would stop matching. Kept in the operator's secret escrow with `pukumahi_ledger_key`; a restore needs it present. A key-check value of the key is stored in `pukumahi_control.agents` and in bundles ([data-platform.md](data-platform.md)), and an agent whose loaded key does not match answers `503 agent_key_mismatch` | A lost or wrong key leaves stored hashes unmatchable (correlation dedupe, own-correlation lookup, keyed session lookup) and the agent refuses service; an exposed key lets someone holding the database test guessed IDs against its hashes |
| TLS certificates and keys (only on hops that cross hosts, §3.2) | Operator | The process that serves them | Docker or Kubernetes secrets | Operator policy (§3.4) | Connection fails |
| Data-service JWT signing key | Data service | Data service | Memory | Every start | Tokens die |
| Scrub key (HMAC for placeholders, §4.3) | Harness | Harness | Memory, derived per incarnation | Every start | Placeholders change |

### 3.8 Incident procedure (suspected secret exposure)

1. `pukumahi secret revoke <id>`: immediate, audited. If the Harness must keep running, rotate first (§3.6) and revoke A when B is active.
2. `pukumahi secret rotate`.
3. Review `auth_events` for exchanges from unexpected sources or incarnations in the exposure period, and `pukumahi_auth_denied_total`.
4. Treat everything the process could read as exposed: rotate the Harness environment's secrets, including the agent's provider key, and compare provider usage for that key (§1.8) for spend nobody attributed.
5. If the host or Docker socket may be compromised, rotate every secret in §3.7, because that boundary is not defended (§3.9).
6. Record the incident in the audit log through the operator API.

**Stolen operator key.** The `kid` check ends the thief's tokens, but not what the thief registered before the key was removed.

1. `pukumahi operator disable` the principal: every key and token is cut off at once.
2. Review `operator_events` for the exposure period, and every key and principal added and every role granted since the exposure; disable or remove those the person did not make.
3. Re-key: the person runs `pukumahi keygen` and an admin registers the new key (`pukumahi operator add`; a disabled principal is not re-enabled).
4. Treat what the principal could do in the exposure period as a possible incident: erasures, deploys and `always_allow` changes in `operator_events`.

### 3.9 Support policy (text to publish)

> **Identity and TLS: what is supported.** The `static` credential provider is a long-lived secret. It is supported for development and for Docker Compose deployments, **including Compose deployments that handle sensitive data**, on these terms: (1) the secret is generated by `pukumahi deploy`, stored as a Docker secret file readable only by the agent container, and never placed in `agent.yaml`, environment variables, images or git; (2) it is rotated at least every 180 days and immediately after any suspected exposure; (3) on a single host, containers talk over isolated Docker networks without TLS and are authenticated by token exchange; every connection that crosses a host boundary uses TLS; (4) the Docker host and anyone who can read its files or use its Docker socket are inside the trusted computing base: the design does not defend against them; (5) access tokens are short-lived and bound to the credential that issued them, so revoking the credential revokes the tokens. Kubernetes ServiceAccount identity is a later milestone and is the recommended provider once a Kubernetes deployment exists. This policy limits what is supported; it does not say that Compose cannot be used in production.

## 4. Secret scrubbing

Decision: secrets are scrubbed before the model sees them and before storage, as far as scrubbing can do so without corrupting content the agent legitimately works on.

### 4.1 Statement (to publish)

Scrubbing is a best-effort risk reducer, not a guarantee. It removes (a) the exact values of secrets the platform holds, in common encodings, and (b) in some paths, strings in documented credential formats. It does not find secrets in arbitrary formats, secrets the model or a tool has transformed (base64, hex, reversed, split across lines or chunks), or personal data. **The security boundary for credentials is that they are not present anywhere the model or a tool can read** (§4.6). Scrubbing is the second line, not the first. It is not an erasure mechanism (audited entry redaction provides that).

### 4.2 Where scrubbing runs, and which rules

The rules are in §4.3. Two modes apply:

- **`exact`**: rule 1 only (exact known secret values) replaces; rules 2 and 3 (patterns) **detect and flag**: the hit is counted in `pukumahi_scrub_hits_total{rule,point,action="flag"}` and recorded on the entry, and the content is left unchanged. This is the mode for workspace reads and tool arguments, because keyed assignments, URL userinfo, `Bearer` values and JWT-shaped strings are ordinary content in fixtures, compose files and CI configuration, and rewriting them corrupts a read-modify-write round trip.
- **`full`**: rules 1 to 3 replace.

| Point | What is scrubbed | Mode | Why there |
|---|---|---|---|
| P1 Ingestion | Tool results and file reads from the workspace, once, when they reach the Harness and before they are appended to the Session or placed in a Context | `exact` | The model never sees a known secret value; the Session never stores it. Later Context builds read the already scrubbed entries |
| P1 Ingestion | Trigger payloads and other inbound content that is not workspace content | `full` | Content from outside the platform |
| P2 Model output | Tool-call arguments emitted by the model, before policy, approval, journal and execution | `exact` | A model that learned a value elsewhere cannot export it through an argument |
| P2 Model output | `remember` text, Run notes, Human-request text | `full` | These are stored or shown to people, never executed |
| P3 Data service | Session entries, blob text, Facts at write, in the mode of the entry's kind | as P1/P2 | Defence in depth if the Harness is bypassed or buggy; a second pass costs microseconds |
| P4 Logs | Exception messages and tracebacks, truncated to 512 characters; log records carry identifiers, not content | `full` | Validation errors often echo their input |

Telemetry export has no scrub point: the attribute allowlist (§6.5) admits only identifiers, enumerations, counts and references of at most 256 characters, so there is no content to scrub.

Git adapter streams are not scrubbed ([trust-and-egress.md](trust-and-egress.md)). Large results are scrubbed in segments of 64 KiB that overlap by 4 KiB, so a token or a PEM block (an RSA-4096 private key is about 3.2 KiB) split at a boundary is still seen. Binary blobs are not scrubbed (stated, not hidden). A scrubbed result records `scrub_version` and the number of hits per rule and action on the entry.

### 4.3 Rules, precedence and the format allowlist

The rule set is data, versioned (`scrub_rules.v1`), shipped in the contracts package so the Harness and the data service load the same table, and extendable by the operator in `scrub.yaml` (allow and deny entries, each with a reason). It is deliberately small.

Precedence, first match wins:

1. **Known secrets.** Exact-value match against the registry of every secret the scrubbing process holds, loaded through the `Secret` wrapper from environment or secret files. Matching covers the raw value and its base64, URL-encoded, JSON-escaped and shell-quoted forms.
2. **Prefixed formats.** Documented token shapes, for example GitHub's `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` and `github_pat_` prefixes ([GitHub docs](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github)), cloud access-key prefixes, PEM private-key blocks, `Authorization:` and `Bearer` header values, URL userinfo (`scheme://user:password@host`), and JWT-shaped values.
3. **Keyed assignments.** A value of 8 or more characters assigned to a key whose name matches `password|passwd|secret|token|api[_-]?key|credential|private[_-]?key` (case-insensitive), in `KEY=value`, `key: value` and JSON forms, **unless** the value is a placeholder (`changeme`, `<…>`, `${…}`, `xxx…`, `example`) or is on the allowlist below.
4. **Format allowlist (preserved).** Values in these formats are never redacted or flagged by rules 3 or 5, whatever their entropy: 40- and 64-hex strings and `sha1:`/`sha256:`/`sha512:` digests (git object ids, image digests, content hashes), UUIDs, semantic versions, `sha512-…` and `sha256-…` integrity strings in lockfiles, and ULIDs. They are exempt from rule 2 too unless the prefix is a documented credential prefix, so a 40-hex value that happens to follow `ghp_` is still caught while a bare commit SHA is not.
5. **Entropy rule: off by default.** Entropy detectors are what redact commit SHAs: a hex-entropy plugin such as detect-secrets' default limit of 3.0 bits ([source](https://github.com/Yelp/detect-secrets/blob/master/detect_secrets/plugins/high_entropy_strings.py)) flags random hex strings, which a 40-character SHA is. The setting `scrub.entropy: off | keyed_only` exists; `keyed_only` applies an entropy threshold only to values under rule 3's key names. A plain high-entropy mode is not offered.

Replacement text is `[REDACTED:<rule_id>:<tag>]`, where `tag` is the first 4 hex characters of an HMAC of the value under the per-incarnation scrub key. The model can tell that two redactions are the same value without learning it. An operator-owned allowlist can exempt a pattern, with a reason, and `pukumahi scrub test <file>` shows what the current rules do to a sample in each mode.

### 4.4 Placeholders are not secret handles

The model cannot pass a redacted value back as an argument and have it replaced. Tools that need a credential get it from the Harness or a proxy, not from the model. This keeps the vault out of the trust surface and makes P2 simple: a placeholder in an argument is just text.

### 4.5 Approval binding and scrubbed arguments

The arguments the approval binds ([trust-and-egress.md §2](trust-and-egress.md)) are **the exact bytes stored in the Session entry for the tool call**, which are the P2-scrubbed arguments.

- The policy check, the Human request shown through the operator surface (which renders from the stored entry), the journal's argument hash, the approval and the executed arguments are all the **same object**, produced once at P2. A model that tries to export a known secret in an argument sees it replaced before approval, and the operator approves what will actually run.
- `scrub_version` is recorded on the entry but is not part of the hash. After a park and resume the hash is recomputed from the stored entry, never by re-scrubbing, so a rule-set change between park and resume cannot invalidate an approval.
- A call whose arguments changed because of scrubbing is journaled with `scrubbed: true` and counted in `pukumahi_scrub_hits_total`; it is not blocked, since the placeholder makes it harmless.

### 4.6 Keeping credentials out of the workspace and the runner

- The tool runner has no secrets: no environment secrets, no Docker secret mounts, `agent/` read-only.
- Harness-side code never writes credentials into a workspace: the `Secret` type's `repr` and `str` are redacted; Extension tools receive credentials through the type, not as strings in arguments.
- **`write` and `edit` refuse placeholders.** A `write` or `edit` whose content, after P2, contains a scrub placeholder is refused with an error to the model, so a placeholder is never stored into a file. The check runs after scrubbing: a known secret value in the content also becomes a placeholder at P2 and the call is refused, rather than silently writing the placeholder. File content is otherwise not rewritten by format rules.
- Git and registry credentials are held by the broker, which injects them for the declared destination; the workspace and the runner never see a token ([trust-and-egress.md §5](trust-and-egress.md)). No credential is written into `.git/config`, `.netrc`, `.npmrc` or `.pypirc` inside a workspace.
- Workspace content is external by default, so files read from a repository pass P1 like any other input; a known secret value in a repository file is replaced, and a credential-shaped string is flagged (`exact` mode), not redacted.

## 5. Tool declarations

Effect classes model integrity only, and a tool whose arguments leave the host is outbound communication even when read-only. Every tool therefore carries an Effect class and an `egress` flag, declared by the operator. MCP tools are Later ([trust-and-egress.md](trust-and-egress.md)).

### 5.1 Scope

Declarations are the operator-owned input of the Harness's tool policy. This section defines the record, the hash that binds it to a tool definition, what happens to undeclared or changed tools, and how approval volume is bounded. Whether an effect asks for approval is decided at the sink by the destination allowlist and `auto_effects` ([trust-and-egress.md §2](trust-and-egress.md)).

### 5.2 Declaration record

Declarations are operator-owned (`tool-declarations.yaml`, loaded by `pukumahi deploy` into the data service with an audit row). The Harness reads them as input and cannot edit them. Declaration versions are history: a restore or import brings them back as recorded, and which declarations are current is set only by deploy registration ([data-platform.md](data-platform.md#14-provisioning-by-pukumahi-deploy)).

```yaml
tools:
  - name: search_issues
    definition_hash: "sha256:…"      # §5.3
    effect_class: read               # read | workspace | memory | external | destructive
    egress: true                     # arguments leave the host
    declared_by: alice
    declared_at: 2026-12-15T10:02:11Z
```

- **Key.** A declaration matches a tool by `(name, definition_hash)`.
- **Undeclared.** A tool with no matching declaration is withheld from the model (§5.5).
- Outcome reports and event deliveries to receivers outside the deployment are egress by definition; they go to the receiver's registered callback and are governed by [orchestration-and-operators.md §4.1](orchestration-and-operators.md), not by tool declarations.

### 5.3 Definition hash

`definition_hash = SHA-256(JCS(d))`, where JCS is the JSON Canonicalization Scheme ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)) and `d` is the object

```json
{ "name": …, "description": …, "inputSchema": …, "outputSchema": … }
```

taken from the tool's registration, with absent fields omitted. These are the fields that reach the model or policy. A change to the description counts: a rewritten description is a known injection vector.

### 5.4 Runtime handling

At Harness start the Harness registers its tools and computes hashes. For each tool: a matching declaration is used; a tool with none is withheld (§5.5). A tool's definition does not change while the process runs. A parked approval for a call whose tool hash differs from the one approved is invalidated on resume.

### 5.5 Undeclared tools

A tool must be declared to be offered to the model. An undeclared tool is always withheld: the model never sees it, so it can create no Human request, and there is no setting that offers it. An egress effect needs a canonical operation that the broker can derive from the declaration, so an undeclared tool has nothing an approval could bind ([trust-and-egress.md §2](trust-and-egress.md)).

### 5.6 Changing a declaration

A changed definition (a new `definition_hash`) is undeclared until the operator declares it. `pukumahi deploy --plan` lists registered tools with no matching declaration and declarations that match no registered tool; `pukumahi tools diff` prints the field diff between a declared and a registered definition. A new definition is raised **once per change**, not per call: `pukumahi_tool_declaration_drift_total{tool}`, an alert, and a single operator alert event listing the changed tools. It does not create a Human request.

### 5.7 Bounding approval volume

1. **Undeclared tools are withheld** (§5.5), so an unreviewed definition creates no Human requests.
2. **Drift is raised once** (§5.6).
3. **Caps.** The per-agent open-request cap, which is the parked-Run cap (`max_parked_runs`, [execution.md §6.5](execution.md); every open approval belongs to a parked Run) together with `questions.max_open` ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)), bounds how many requests can be open at once, so a tool that asks on every call cannot flood operators.

## 6. Observability operations

One telemetry profile exists and it has no setting. This section defines what it emits, the span model, the metrics, the alert rules, the absence-based alerts, the export limits, `pukumahi inspect` and Harness readiness.

### 6.1 Scope

Telemetry never carries content. An operator who needs to see what a model received or returned uses `pukumahi inspect` (§6.8), under principal authentication and inside the deletion, grant and backup boundary. Spans carry inspect references for that. Long-parking Runs are split into per-segment spans with links (§6.2); absence alerts come from last-seen records in the data service (§6.4).

### 6.2 Spans

A Run can park for days. The Python SDK exports a span when it ends ([span lifetime](https://opentelemetry.io/docs/specs/otel/trace/api/)), so one Work-item-to-Outcome span would be invisible until the Run ends. Therefore:

- **One trace per active segment.** A segment is one continuous stretch of the Run executing: from claim or resume until park, completion or drain. Segment 1 is a child of the intake span (the Work item stores the `traceparent`). Segment *k* > 1 is a new root with **links** to the previous segment and to the Human-request span (Add Link, [trace API](https://opentelemetry.io/docs/specs/otel/trace/api/)). All segments carry `pukumahi.run.id`. `[INFERENCE]` that a single trace spanning days exceeds the assembly windows of typical trace backends; links avoid depending on that.
- **Segments are indexed in the data service.** `run_segments(run_id, idx, trace_id, span_id, started_at, ended_at, end_reason, incarnation_id)` is written at segment start and end, so `pukumahi inspect` can rebuild the chain even when a segment never exported.
- **Flush points.** The segment span ends and is force-flushed (bounded 5 s) at park, completion and drain. A crashed incarnation never exports its open segment span; its ended child spans (turns, model calls, tools) were already exported (the batch delay defaults to 5 s, [SDK env vars](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md)) and appear as children of a missing parent. The next incarnation's recovery segment links to the stored segment context. This limitation is stated, not hidden.
- **Parking is a span with explicit timestamps.** The data service emits `pukumahi.human_request` when the request resolves (answered, denied, expired to deny, expired to default, cancelled), with `start = created_at` and `end = resolved_at` set explicitly. The span exists only after resolution, so nothing stays open for days. It links to the parked segment and to the resuming Work item.
- **Span set.**

| Span | Emitter | Interval | Key attributes |
|---|---|---|---|
| `pukumahi.trigger.intake` | Data service | Request to response | `pukumahi.trigger.source`, `pukumahi.trust.level`, `pukumahi.intake.result`, `pukumahi.work_item.id` |
| `pukumahi.run.segment` | Harness | Claim or resume to park, complete or drain | `pukumahi.run.id`, `pukumahi.work_item.id`, `pukumahi.session.id` (opaque UUID), `pukumahi.segment.index`, `pukumahi.segment.kind` (`initial`, `resumed_answer`, `resumed_recovery`), `pukumahi.segment.end_reason`, `pukumahi.config.version`, `pukumahi.queue.wait_ms`, `pukumahi.inspect.ref` |
| `pukumahi.run.turn` | Harness | One turn | `pukumahi.turn.index`, `pukumahi.stop_reason`, `pukumahi.inspect.ref` |
| `chat {model}` / `embeddings {model}` (GenAI) | Harness | Per attempt | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.*`, `pukumahi.attempt.id`, `pukumahi.attempt.state`, `pukumahi.budget.charged_usd`, `pukumahi.cache.read_tokens`, `pukumahi.cache.write_tokens`, `pukumahi.inspect.ref`, `pukumahi.entry.seq` (the request and response entries) |
| `execute_tool {tool}` | Harness | Per call | `gen_ai.tool.name`, `pukumahi.effect_class`, `pukumahi.egress`, `pukumahi.approval.id`, `pukumahi.journal.status`, `pukumahi.scrubbed`, `pukumahi.journal.key` |
| `pukumahi.human_request` | Data service | Created to resolved | `pukumahi.human_request.kind`, `pukumahi.human_request.result`, `pukumahi.human_request.wait_ms`, `pukumahi.approver.principal` (opaque id), `pukumahi.inspect.ref` |
| `pukumahi.compaction`, `pukumahi.memory.job`, `pukumahi.schedule.fire`, `pukumahi.outbox.delivery` | Harness, data service or broker | Per occurrence | kind (for a delivery: `result`, `event`), source, result |

Every span that belongs to a Run carries the opaque references `pukumahi inspect` resolves: `pukumahi.inspect.ref`, and on model-call and tool spans the entry sequence numbers and journal key above. They are identifiers, not content.

`pukumahi.session.id` is the Session's UUID, **never the thread key**: a keyed thread's key can be an email address or a user id, which is personal data.

### 6.3 Metrics

Every metric this specification defines is named `pukumahi_…` in Prometheus form; the one exception is the standard GenAI client metric, which keeps its OpenTelemetry name. OTLP counters become `*_total` and unit `s` becomes `_seconds` under the OpenTelemetry compatibility rules ([Prometheus compatibility](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/compatibility/prometheus_and_openmetrics.md)). Resource attributes `pukumahi.agent` and `service.name` (`pukumahi-harness` or `pukumahi-data`) become target labels. **Labels are bounded**: only operator-configured names (`source`, `schedule`, `tool`) or fixed enumerations. Never `run_id`, `work_item_id`, `session_id` or any free text. `pukumahi deploy` rejects configurations that would create more than 100 distinct values for any label.

| Metric | Type, unit | Labels | Source | Meaning |
|---|---|---|---|---|
| `pukumahi_work_items{state}` | gauge | `state` queued, active, parked, blocked | data | Count by state |
| `pukumahi_work_item_queue_age_seconds` | gauge | `priority` | data | Age of the oldest queued item, excluding items behind a parked thread |
| `pukumahi_work_item_wait_seconds` | histogram | `source`, `priority` | data | Accepted to claimed. Buckets 1 s, 5 s, 30 s, 2 min, 10 min, 1 h, 6 h, 24 h |
| `pukumahi_intake_total` | counter | `source`, `result` accepted, duplicate, rate_limited, rejected_full | data | Intake decisions; an overloaded intake answers 429 and nothing accepted is later dropped |
| `pukumahi_runs_total` | counter | `outcome`, `stop_reason`, `trust` | harness | Finished Runs; `trust` is the Trigger's trust level |
| `pukumahi_run_duration_seconds` | histogram | `outcome` | harness | Active time, excluding parked time |
| `pukumahi_run_slots` | gauge | `state` used, total | harness | `max_concurrent_runs` use |
| `pukumahi_parked_runs`, `pukumahi_parked_oldest_age_seconds` | gauge | | data | Parked Runs |
| `pukumahi_parked_runs_limit` | gauge | | data | Configured bound ([execution.md §6.5](execution.md)) |
| `pukumahi_human_requests_total` | counter | `kind`, `result` answered, denied, expired_deny, expired_default, cancelled | data | Resolutions |
| `pukumahi_human_request_wait_seconds` | histogram | `kind` | data | Created to resolved |
| `pukumahi_journal_unknown`, `pukumahi_journal_unknown_oldest_age_seconds` | gauge | `effect_class` | data | Unresolved `unknown` journal entries |
| `pukumahi_tool_calls_total` | counter | `tool`, `effect_class`, `result` | harness | Calls |
| `pukumahi_tool_call_duration_seconds` | histogram | `tool` | harness | Duration |
| `pukumahi_approvals_pending` | gauge | | data | Open approval requests |
| `pukumahi_approval_notice_oldest_undelivered_age_seconds` | gauge | | data | Age of the oldest open approval whose `human_request.opened` delivery is not `delivered`, or that has no `events` callback to deliver to; 0 when there is none |
| `pukumahi_budget_charged_usd_total` | counter | `purpose` | data | Charged spend, estimated charges included |
| `pukumahi_budget_estimated_usd_total` | counter | `purpose` | data | Portion charged as estimated (unknown outcomes) |
| `pukumahi_budget_attempts_total` | counter | `purpose`, `state` | data | Attempts by terminal state |
| `pukumahi_budget_refusals_total` | counter | `reason` exhausted, unpriced_model, bound_unproven | data | Refused attempts |
| `pukumahi_budget_bound_violation_total`, `pukumahi_budget_price_mismatch_total` | counter | | data | §1.5, §1.2 |
| `pukumahi_budget_provider_breaker_open` | gauge | `provider` | harness | §1.7 |
| `pukumahi_provider_429_total` | counter | `provider`, `kind` rate, spend_cap | harness | Provider 429 responses (§1.7) |
| `pukumahi_price_table_age_seconds` | gauge | | data | Since `valid_as_of` |
| `pukumahi_agent_database_state` | gauge | `agent`, `state` ok, schema_incompatible, unavailable | data | §2.8 |
| `pukumahi_inspect_requests_total` | counter | `result` ok, denied, not_found, rate_limited, audit_failed | data | `pukumahi inspect` requests (§6.8) |
| `pukumahi_inspect_integrity_mismatch_total` | counter | | data | Reconstructed request differs from the recorded hash without a redaction to explain it |
| `gen_ai.client.operation.duration` | histogram, s | GenAI attributes | harness | The standard GenAI client metric ([metrics conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md)) |
| `pukumahi_model_tokens_total` | counter | `type` input, output, cache_read, cache_write | harness | Token usage by type |
| `pukumahi_memory_backlog_jobs`, `pukumahi_memory_backlog_oldest_age_seconds` | gauge | `kind` | data | §6.4 |
| `pukumahi_memory_backlog_over_threshold_seconds` | gauge | | data | §6.4 |
| `pukumahi_memory_held_pending`, `pukumahi_memory_held_oldest_age_seconds` | gauge | | data | Items held for a deletion-related review ([memory.md](memory.md)) |
| `pukumahi_memory_channel_enabled{channel}` | gauge | `channel` keyword, semantic | data | 0 or 1 |
| `pukumahi_component_last_seen_age_seconds` | gauge | `component` harness, scheduler, maintenance_worker, delivery | data | **Computed at scrape time from the database clock** (§6.4) |
| `pukumahi_agent_desired_running` | gauge | | data | 1 unless an operator stopped the agent |
| `pukumahi_schedule_overdue_seconds` | gauge | `schedule` | data | `max(0, now - next_fire_at)` for unclaimed due schedules |
| `pukumahi_schedule_missed_total` | counter | `schedule`, `policy` | data | Missed-run policy applications |
| `pukumahi_schedule_suspended` | gauge | `schedule` | data | 1 while the schedule is suspended by the no-progress guard (§1.14) |
| `pukumahi_erasure_events_total` | counter | `event` review_ready, agent_held, complete | data | Erasure alert events (§1.14) |
| `pukumahi_erasure_review_waiting_seconds` | gauge | | data | Age of the open erasure review, 0 when none (§1.14) |
| `pukumahi_outbox_pending`, `pukumahi_outbox_oldest_age_seconds` | gauge | `kind` result, event | data | Delivery outbox |
| `pukumahi_deliveries_total` | counter | `kind`, `result` | broker | Deliveries |
| `pukumahi_data_requests_total`, `pukumahi_data_request_duration_seconds` | counter, histogram | `route`, `status` | data | API |
| `pukumahi_db_pool_in_use`, `pukumahi_db_up` | gauge | | data | Database health |
| `pukumahi_schema_version` | gauge | | data | §2.3 |
| `pukumahi_volume_free_ratio`, `pukumahi_db_bytes`, `pukumahi_blob_bytes` | gauge | `volume`, `kind` | data | Space (workspace and blobs measured by the data service and the Harness) |
| `pukumahi_tls_certificate_not_after_timestamp_seconds` | gauge | `role`, `subject` | all | §3.5 |
| `pukumahi_auth_denied_total` | counter | `reason` | data | §3.6 |
| `pukumahi_tools{state}`, `pukumahi_tool_declaration_drift_total` | gauge, counter | `tool`, `state` declared, withheld, drifted | harness | §5 |
| `pukumahi_scrub_hits_total` | counter | `rule`, `point`, `action` redact, flag | harness, data | §4 |
| `pukumahi_telemetry_dropped_total` | counter | `signal`, `reason` | harness | Spans or batches dropped (queue full, oversize) |
| `pukumahi_harness_data_outage_exceeded_total` | counter | | harness | §2.6 |

Backup and WAL-archive metrics and their alerts are owned by [data-platform.md](data-platform.md).

### 6.4 Alert rules (examples)

Prometheus rule syntax; `for` delays and `keep_firing_for` are per the [alerting rules docs](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/). Thresholds are defaults for the team tier, not measured values.

**Why some alerts are computed in the data service.** A metric that the Harness exports disappears when the Harness dies, so "the scheduler stopped" cannot be detected by looking at what the Harness says. `absent()` returns 1 only when the vector has no elements ([function docs](https://prometheus.io/docs/prometheus/latest/querying/functions/)) and needs exact selectors, so a rule file is generated per agent by `pukumahi deploy`. The absence signals therefore come from **last-seen records in the database**: the Harness posts a liveness heartbeat to the data service (§6.9), the scheduler loop writes `component_heartbeats(component, incarnation_id, last_seen_at)` on every tick (at most every 15 s), and the data service exports `pukumahi_component_last_seen_age_seconds = now() - last_seen_at` using the database clock at scrape time. The age therefore keeps growing while the component is dead, and a live data service is enough to alert. This heartbeat is observability only; it is unrelated to ownership (§0.2).

```yaml
groups:
- name: pukumahi-liveness
  rules:
  - alert: Watchdog                       # always firing; routed to an external dead-man's-switch receiver
    expr: vector(1)
    labels: { severity: none }
  - alert: AoDataServiceDown              # one data service for the platform; its loss stops every agent
    expr: up{job="pukumahi-data"} == 0 or absent(up{job="pukumahi-data"})
    for: 2m
    labels: { severity: critical }
  - alert: AoHarnessSilent
    expr: pukumahi_component_last_seen_age_seconds{component="harness"} > 300 and on(pukumahi_agent) pukumahi_agent_desired_running == 1
    for: 2m
    labels: { severity: critical }
  - alert: AoSchedulerStalled
    expr: pukumahi_component_last_seen_age_seconds{component="scheduler"} > 180
    for: 2m
    labels: { severity: critical }
  - alert: AoScheduleOverdue
    expr: pukumahi_schedule_overdue_seconds > 300
    for: 5m
    labels: { severity: warning }
  - alert: AoScheduleSuspended
    expr: pukumahi_schedule_suspended == 1
    labels: { severity: warning }
  - alert: AoErasureEvent                   # operator notice: review ready, agent held, erasure complete
    expr: increase(pukumahi_erasure_events_total[15m]) > 0
    labels: { severity: info }
  - alert: AoErasureReviewWaiting           # the loop is stalled on a human
    expr: pukumahi_erasure_review_waiting_seconds > 4 * 3600
    labels: { severity: warning }
- name: pukumahi-work
  rules:
  - alert: AoQueueAgeHigh
    expr: pukumahi_work_item_queue_age_seconds{priority="normal"} > 900
    for: 10m
    labels: { severity: warning }
  - alert: AoAgentDatabaseUnavailable
    expr: pukumahi_agent_database_state{state!="ok"} == 1
    for: 5m
    labels: { severity: critical }
  - alert: AoInspectAuditFailure
    expr: increase(pukumahi_inspect_requests_total{result="audit_failed"}[10m]) > 0
    labels: { severity: critical }
  - alert: AoJournalUnknownStale
    expr: pukumahi_journal_unknown_oldest_age_seconds > 3600
    labels: { severity: warning }
  - alert: AoHumanRequestExpiredDeny         # an expiry that denies must not pass silently
    expr: increase(pukumahi_human_requests_total{result="expired_deny"}[15m]) > 0
    labels: { severity: warning }
  - alert: AoParkedNearLimit
    expr: pukumahi_parked_runs / pukumahi_parked_runs_limit > 0.8
    for: 10m
    labels: { severity: warning }
  - alert: AoApprovalNoticeUndelivered        # an open approval nobody has been told about
    expr: pukumahi_approval_notice_oldest_undelivered_age_seconds > 300
    for: 5m
    labels: { severity: critical }
- name: pukumahi-budget
  rules:
  - alert: AoProviderSpendCap
    expr: increase(pukumahi_provider_429_total{kind="spend_cap"}[5m]) > 0
    labels: { severity: critical }
  - alert: AoBudgetBoundViolation
    expr: increase(pukumahi_budget_bound_violation_total[1h]) > 0
    labels: { severity: warning }
  - alert: AoProviderBreakerOpen
    expr: pukumahi_budget_provider_breaker_open == 1
    for: 15m
    labels: { severity: warning }
  - alert: AoPriceTableStale
    expr: pukumahi_price_table_age_seconds > 90 * 86400
    labels: { severity: warning }
  - alert: AoMemoryBacklogStuck
    expr: pukumahi_memory_backlog_over_threshold_seconds > 86400
    labels: { severity: warning }
- name: pukumahi-platform
  rules:
  - alert: AoTlsCertExpiringSoon
    expr: (pukumahi_tls_certificate_not_after_timestamp_seconds{role!="trust_anchor"} - time()) < 21 * 86400
    labels: { severity: warning }
  - alert: AoTlsCertExpiryCritical
    expr: (pukumahi_tls_certificate_not_after_timestamp_seconds{role!="trust_anchor"} - time()) < 7 * 86400
    labels: { severity: critical }
  - alert: AoTlsCaExpiring
    expr: (pukumahi_tls_certificate_not_after_timestamp_seconds{role="trust_anchor"} - time()) < 180 * 86400
    labels: { severity: warning }
  - alert: AoVolumeFreeLow
    expr: pukumahi_volume_free_ratio < 0.15
    for: 10m
    labels: { severity: warning }
  - alert: AoOutageWindowExceeded
    expr: increase(pukumahi_harness_data_outage_exceeded_total[1h]) > 0
    labels: { severity: critical }
  - alert: AoToolDeclarationDrift
    expr: increase(pukumahi_tool_declaration_drift_total[1h]) > 0
    labels: { severity: warning }
```

The rendered rules are the **primary operator path**. The `events` callbacks are a second path and share the fate of their receiver (an alert that n8n is down would go to n8n), so no condition depends on them alone. `AoHumanRequestExpiredDeny`, `AoScheduleSuspended` and `AoErasureEvent` are each paired with an **alert event, not only a metric**: the data service, in the same transaction that applies the expiry deny or the suspension, writes an operator-alert `event` delivery to the agent's `events` callbacks in the outbox (an expired approval's parked tool call is denied and the Run continues on the denial; the suspension and the erasure events are §1.14). `AoApprovalNoticeUndelivered` fires when an open approval's `human_request.opened` event has not been delivered, including when the agent has no `events` callback at all. `pukumahi deploy` warns when an agent declares any tool that can ask for approval (an Effect class other than `read`, or `egress: true`) and has no `events` callback.

**Memory backlog.** The backlog is pending extraction and embedding jobs. The data service tracks `backlog_over_threshold_since` (set when `pending_jobs > threshold` or the oldest job is older than `max_age`; cleared when both are below), and `pukumahi_memory_backlog_over_threshold_seconds` is exported. The alert fires when it exceeds 24 hours; `/status` shows `memory: degraded`. Nothing spends automatically and jobs are never dropped (nothing is deleted automatically, ADR-0015). Job order is extraction first, then embedding and backfill. A job whose attempt is refused by its `job` scope (§1.1) stays pending and counts in the backlog.

### 6.5 What telemetry carries

| | |
|---|---|
| Spans | An attribute allowlist (§6.2): identifiers, enumerations, counts, durations, costs and the opaque references (`pukumahi.inspect.ref`, `pukumahi.entry.seq`, `pukumahi.journal.key`). No prompts, completions, tool arguments or results, file paths, URLs, error text |
| Content in spans | None; content is **fetched** through `pukumahi inspect` (§6.8), under principal authentication, grants, redaction and deletion |
| Deletion and erasure | Nothing to erase in telemetry: the references are identifiers and sequence numbers. An entry they point to follows erasure and renders as erased |

Telemetry exports no content, so there is no telemetry exclusion from erasure and no content-bearing endpoint to account for.

**Names follow the pinned conventions.** The GenAI conventions are in `Development` status and put content on span attributes gated by one explicit configuration option ([GenAI spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md)). The Harness never sets that option. TD-20 keeps the attribute names in `pukumahi.harness.observability.genai`, pinned to a conventions version recorded in the resource attribute `pukumahi.semconv.version`; moving the pin updates the allowlist.

**No ambient exporter.** The Harness builds its exporters itself from `telemetry.endpoint` and the explicit CA setting for a remote collector (§3.2). It ignores `OTEL_EXPORTER_OTLP_*` and `OTEL_TRACES_EXPORTER` variables from the environment, so a stray variable cannot redirect spans. An allowlist exporter wrapper applies the attribute allowlist at the **export boundary** of every exporter, not in instrumentation, because auto-instrumentation libraries add attributes such as `url.full` and header values that this design does not control.

**Error text and metrics.** Error spans carry an error class and code, not messages. Metrics never carry content.

### 6.6 Export size limits

Defaults, so that export cannot silently drop or balloon. The SDK defaults are "no limit" for attribute value length and 128 attributes, events and links ([SDK env vars](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md)), and the batch processor counts spans, not bytes.

| Limit | Value |
|---|---|
| Max attribute value length | 256 characters |
| Max attributes, events, links per span | 64, 16, 8 |
| `max_export_batch_size` (spans) | 256 |
| `max_queue_size` (spans) | 2,048 |
| Worst-case batch size | about 256 × 4 KiB ≈ 1 MiB |
| Worst-case queue memory | about 8 MiB |

The worst-case batch is checked against the receivers: gRPC's default maximum receive size is 4 MiB ([grpc-go](https://pkg.go.dev/google.golang.org/grpc#MaxRecvMsgSize)), and the collector's HTTP receiver defaults to 20 MiB ([confighttp](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/confighttp/README.md)); the receiver's gRPC limit is configurable through `max_recv_msg_size_mib` ([configgrpc](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/configgrpc/README.md)). Batches stay under 4 MiB so that defaults work, and `pukumahi deploy` warns when the configured values could exceed the receiver's limit. When the queue is full, spans are dropped oldest-first and counted in `pukumahi_telemetry_dropped_total`; the Run is never blocked by telemetry. Traces are sampled with `parentbased_always_on` by default (`telemetry.sample_ratio` to change), since volume at the ADR-0015 targets is low. The `pukumahi inspect` and Session-export commands cap output to 64 MiB per invocation unless `--all` is given.

### 6.7 Collector exposure, persistence and retention (document for operators)

- The collector is operator-owned infrastructure outside the data layer. It holds identifiers, enumerations, counts, durations, costs and entry sequence numbers.
- Document, per deployment: who can query it, where it persists data, retention, whether it is backed up, and which other systems receive from it.
- A collector on another host is reached over TLS with an operator-configured CA (§3.2).

### 6.8 Inspecting Runs

**What it is.** `pukumahi inspect <ref>` is the CLI over the operator API (`GET /v1/operator/agents/{a}/inspect/…`): a read-only view that shows, for every model call of a Run, exactly what was sent to the provider and what came back. `<ref>` is a Run ID or a Human request ID (a request ID resolves to its Run and shows the request's stored view). Output is text, or JSON with `--json`. It exports nothing: the content stays inside the deletion, grant and backup boundary, which is why the span references plus `pukumahi inspect` are the way to get visibility. It needs an operator principal with the `viewer` role. A web viewer is Later, with the approval page.

**What is stored so that "exactly" is true.**

```sql
attempt_payloads(attempt_id uuid primary key references attempts,
  request_manifest jsonb,        -- the complete ordered references and parameters (below)
  request_sha256 bytea,          -- hash of the canonical request body that was handed to the SDK
  request_bytes bigint,
  response_blob_sha256 bytea null,   -- assembled provider message; the Session response entry references the same blob
  response_bytes bigint null,
  request_headers jsonb,         -- allowlisted: API version, beta flags; never credentials
  response_headers jsonb null,   -- allowlisted: request id, rate-limit headers, retry-after
  adapter_version text, render_version text);
```

- **Request.** The canonical request is the adapter's request object (model, system prompt, tool definitions, messages, `max_tokens` as sent, thinking settings, cache-control markers) serialised with JCS ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)); `request_sha256` is its hash. The content was already scrubbed at ingestion and on model output (§4.2), so `pukumahi inspect` shows what the model saw, not raw known secrets.
- **Manifest, not copies.** `request_manifest` is the complete ordered list of references for that attempt: Session entries (entry id plus how the Context policy rendered it: as is, tool result cleared, compaction summary) and blobs, plus the parameters. The situation block (the per-call section that carries Objective checklist text) is stored as a blob and referenced by the manifest, so erasure scans it like any other blob ([memory.md](memory.md)). There are no deltas and no base attempts; each attempt stands alone. `pukumahi inspect` renders from the entries and blobs, so an **erased or redacted entry shows as erased** and the payload row never holds a second copy of content that erasure must chase. After rendering, it re-hashes the reconstructed request: a mismatch explained by redacted or erased entries is shown as such; any other mismatch increments `pukumahi_inspect_integrity_mismatch_total` and is shown as an integrity warning. A blob that a restore reported missing renders as missing (data-platform.md §5).
- **Response.** The assembled provider message (content blocks including thinking blocks as returned), stop reason, usage and request id. Raw server-sent events are not kept. A failed or unknown attempt has a request and its state but no response.
- **Size** `[INFERENCE]`: new bytes per call are the response, the appended segments (the Session's own growth) and one manifest of about 40 references at about 40 bytes each, 1.6 KB, so manifests cost about 16 MB a day per agent at 10,000 calls. The load test measures it. Retention follows the Session; deleting a Session deletes its payload rows and releases the blobs for garbage collection. Payload rows and the blobs they reference are covered by the backup of [data-platform.md §5](data-platform.md) and counted in the per-agent byte quotas ([data-platform.md §2.4](data-platform.md)).

**The output.** Run header (agent, Work item, Trigger source, Trigger trust level, Outcome, config version, Budget used, segments). Then per segment and turn, per attempt: state (`open`, `settled`, `settled_estimated`, `released`), model requested and served, price version, `max_tokens` sent, thinking settings, latency, usage by type, charged amount and whether it is estimated, stop reason, provider request id. The request is shown as the messages new since the previous call, and `--full-request` prints the whole request; the response blocks follow; tool calls name their journal entries and approval records. Parked periods appear as gaps between segments with the Human request named. `--attempt <attempt_id>` shows one call.

**Authentication and authorisation.** A principal token (§3.6a) with role `viewer` or above whose agent scope includes the Run's agent. Agent and service credentials get 403 `principal_required`. A Run outside the principal's scope, or one that does not exist, gets 404, so existence is not disclosed. The route is served only on the operator API listener ([data-platform.md §3](data-platform.md)), never on one the Harness can reach. There is no platform-level directory of Run IDs: `pukumahi inspect` takes `--agent`, or without it asks each agent in the principal's scope in turn, as `pukumahi inbox` does.

**Audit.** Every request is appended to `operator_events` **before** any content is returned; if the append fails, the response is 503 and nothing is shown (`result = audit_failed`). Fields: time, principal, `auth_method`, session id, agent, `run_id`, `attempt_id` when given, the parts read (request, response, full), bytes returned, source address, and the result (`ok`, `denied`, `not_found`, `rate_limited`). Denied requests are audited too. Per principal: at most 60 requests a minute, 20 of them full-payload reads. `pukumahi audit inspect --principal … --since …` lists reads; an unusual volume is a review item, not a metric label (principals are not metric labels).

**Terminal-safe output.** Run content is attacker-influenced and operators read it. Text output replaces control characters other than newline and tab, escape sequences included, with visible escapes; nothing in content is interpreted or fetched. JSON output escapes them as JSON does. Text output cuts one message at 64 KiB with a note, and `--full` prints it whole.

**References from traces and events.** `pukumahi.inspect.ref` on a segment or model-call span is the Run ID (a model-call span also carries `pukumahi.attempt.id`, so `pukumahi inspect <run_id> --attempt <attempt_id>` opens that call); on an `pukumahi.human_request` span it is the request ID. The `human_request.opened` event carries the request ID, which `pukumahi inspect` also accepts. References are identifiers, not content, so they are on the export allowlist. Run IDs and request IDs are random UUIDs, and knowing one grants nothing without authentication.

**Non-goals.** `pukumahi inspect` edits nothing, replays nothing and approves nothing: approvals and answers are made only with `pukumahi approve` and `pukumahi answer` ([§3.6a](#36a-operator-principals-and-service-credentials)). There is no cross-Run search; that is `search_sessions` and Memory. A web viewer, with the web approval page and its login and CSRF design, is Later.

**Tests.** Audit failure returns 503 and prints nothing; a service token gets 403 and an out-of-scope principal 404; an escape sequence in a tool result is printed inert; a redacted entry renders as erased and does not raise the integrity counter; an altered stored segment raises it; every `pukumahi.inspect.ref` in a span resolves.

### 6.9 Harness health and readiness

The Harness opens **no inbound port**. Readiness is exposed in two places, neither a listener on the Harness:

- **Heartbeat to the data service.** The Harness posts a liveness heartbeat (at most every 15 s; endpoint indicative `POST /v1/incarnations/{id}/heartbeat`) carrying its state. The data service records it in `component_heartbeats` and exports it as `pukumahi_component_last_seen_age_seconds{component="harness"}` (§6.4); `/status` per agent shows the state. The heartbeat reports liveness only and never fences or transfers ownership (§0.2).
- **Compose healthcheck by exec.** The generated Compose file sets the Harness healthcheck to the command `pukumahi-harness health`, which reads a local state file that the Harness rewrites every 10 s (`{state, incarnation_id, written_at}`) and opens no socket. States: `starting` (not yet registered), `ready`, `degraded` (outage pause, §2.6), `draining` (SIGTERM received, [execution.md §3.5](execution.md)). The command exits 0 for `ready` and `degraded`, and 1 for `starting`, `draining` and a file older than 30 s. A `degraded` Harness is healthy to Docker, because restarting it cannot fix a data-service outage.

The data service has its own listeners and answers `/health` (process up) and `/ready` (databases reachable, startup check of §2.3 passed for at least one agent) on its operator-facing listener; its Compose healthcheck uses them.

## 7. Backup, restore and cluster governance

Owned by [data-platform.md](data-platform.md) (§5 backup and restore, §2 resource governance). Operations requires these of it:

- Everything this specification adds to the per-agent databases (`attempts`, `attempt_payloads` with the blobs they reference, `run_segments`, `auth_events`, `operator_events`, `component_heartbeats`) and to `pukumahi_control` (credential registry, principals) is inside the backup and is restored consistently with the agent it describes.
- Deploy-loaded state ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)): price versions and egress config versions (which carry the tool declarations) come back as history with their IDs and references, and what is current is set only by registration after the restore. Schedules, `agent.yaml` Objectives and callbacks come back with `enabled` cleared and their runtime state intact; registration sets `enabled`.
- `agent_key` and the other key material live in the secrets directory, outside the databases. A restore needs them present: hashed correlation IDs and session keys in the restored data match only under the same key, and an agent whose key does not match its stored key-check value answers `503 agent_key_mismatch` (§3.7).
- After a restore the agent is in recovery mode, so no Run spends against a stale view ([data-platform.md §5](data-platform.md)). Spend after the restore point is lost with the database; the provider-side workspace limits (§1.8) bound what could have been spent.
- Revocations and rotations are security records written to the ledger outside the databases before the database commit (§3.6), so a restore cannot resurrect a revoked credential.
- The data service is a single process with in-memory state (the JWT signing key and the credential and principal tables). Exactly one instance runs; a restart means token re-exchange with jitter (§2.6), and its recovery objective is every agent's.
- Resource governance (connection allocation, WAL headroom, byte quotas, heavy-job scheduling, aggregate admission) is per [data-platform.md §2](data-platform.md); `pukumahi deploy --plan` prints the allocation for 20 agents.

## 8. Commands, files and settings

### 8.1 Commands introduced here

| Command | Purpose | § |
|---|---|---|
| `pukumahi deploy [--plan]` | Provision databases and secrets; load prices, declarations and schedules; run expand migrations; validate settings; render alert rules | 1.2, 2, 3 |
| `pukumahi-data migrate [--check] [--all]` | Run migrations; dry-run the startup check | 2 |
| `pukumahi deploy status` | Print service and certificate status | 3 |
| `pukumahi secret rotate`, `pukumahi secret revoke` | Credentials | 3 |
| `pukumahi tools diff` | Field diff between a declared and a registered tool definition | 5 |
| `pukumahi scrub test` | Check rules against a sample, per mode | 4 |
| `pukumahi inspect [--agent A]` | Read-only view of a Run's model calls, by Run ID or Human request ID (§6.8); needs the `viewer` role | 6 |
| `pukumahi operator add`, `pukumahi operator disable`, `pukumahi operator grant` | Operator principals; each needs `admin`. `pukumahi keygen` is the operator's side of key-pair authentication ([orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)) | 3 |
| `pukumahi audit inspect` | List `pukumahi inspect` reads by principal and time | 6 |
| `pukumahi schedule resume <id>` | Resume a schedule suspended by the no-progress guard; role `admin` | 1.14 |
| `pukumahi-harness health` | Compose healthcheck: read the local state file, exit 0 or 1 | 6.9 |

### 8.2 `agent.yaml` additions (starting shape)

The configuration schema is owned by [architecture.md](../architecture.md); this shows only the keys operations defines.

```yaml
budgets:
  no_progress: { failed_runs_pause_after: 3 }   # §1.14
  run: { max_turns: 40, max_cost_usd: 1.00, max_minutes: 30 }   # derivation in §1.12
  call: { max_output_tokens: 8192 }
  memory:
    job_max_cost_usd: 0.25
    backlog_alert: { pending_jobs: 200, max_age: 24h }
  provider:
    retry: { max_attempts: 3 }
    breaker: { unknown_attempts: 3, within: 5m, pause: 10m }
cache: { ttl: 5m }                            # per source overridable; 1h doubles the write price
lifecycle: { outage_window: 15m }             # shutdown timeout: execution.md
telemetry:
  endpoint: https://otel.internal:4317
  sample_ratio: 1.0
scrub: { entropy: off }                       # off | keyed_only
```

### 8.3 Roadmap placement

[docs/roadmap.md](../roadmap.md) places the work. This specification assumes the following exists when the first Compose stack runs (M1): the `pukumahi deploy` core (secrets, database provisioning, `migrate`, price-table loading), attempt records and per-Run charging at settlement with the stop rule, `attempt_payloads` manifests (stored from the start; `pukumahi inspect` can follow), the telemetry allowlist exporter with span references, scrubbing P1 to P3, `schema_migrations` headers, and `pukumahi-harness health`. Tool declarations belong with M4. Operations hardening (M7): `pukumahi inspect`, rotation commands, alert rules and the rollout tests of §2.10.

## 9. Unverified items

For the M0.5 spike or implementation, each with the milestone that resolves it:

| Item | Where | Resolved in |
|---|---|---|
| Which HTTP statuses a provider leaves unbilled | §1.4 | M1 (provider adapter tests) |
| Whether a replaced bind-mounted single secret file is visible to a running container (per-agent secrets never rely on it) | §3.3 | M7 (rotation tests) |
| Whether a mounted secrets directory shows new and replaced files to a running shared service, and whether adding an agent recreates nothing (extends P24 of [data-platform.md](data-platform.md)) | §3.3 | M1 |
| Statements verified against PostgreSQL 18 hold on 19 | §2.9 | M0.5 (major-version choice) |
| Which providers' APIs reveal a key's workspace or project, so `pukumahi deploy` can refuse two agents on one | §1.8 | M1 (provider adapter tests) |

## 10. Open

| Item | What is open | Written to work either way | Milestone |
|---|---|---|---|
| Erasure outside the platform | Orchestrator-side and downstream copies | Receivers learn of an erasure through the `pukumahi.result.erased` event for each erased Result; operators through the erasure alert events (§1.14) ([orchestration-and-operators.md §3.7](orchestration-and-operators.md#37-retention-tombstones-and-erasure)) | M7 |
| Postgres major version | Chosen on its merits | Statements here are verified against 18 and `[UNVERIFIED]` for 19 (§2.9) | M0.5 |

## Sources

PostgreSQL 18 documentation: [ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html), [client settings (`lock_timeout`)](https://www.postgresql.org/docs/18/runtime-config-client.html), [SSL setup](https://www.postgresql.org/docs/18/ssl-tcp.html). Others: [pgvector README](https://github.com/pgvector/pgvector), [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), [Compose specification](https://github.com/compose-spec/compose-spec/blob/main/spec.md), [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing), [Anthropic rate limits](https://platform.claude.com/docs/en/api/rate-limits), [extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking), [token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting), [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming), [Usage and Cost API](https://platform.claude.com/docs/en/manage-claude/usage-cost-api), [anthropic-sdk-python constants](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_constants.py), [openai-python constants](https://github.com/openai/openai-python/blob/main/src/openai/_constants.py), [OpenAI chat completions](https://platform.openai.com/docs/api-reference/chat/create), [OpenAI reasoning guide](https://platform.openai.com/docs/guides/reasoning.md), [OpenTelemetry trace API](https://opentelemetry.io/docs/specs/otel/trace/api/), [SDK environment variables](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md), [Prometheus compatibility](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/compatibility/prometheus_and_openmetrics.md), [GenAI spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md), [GenAI metrics](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md), [collector gRPC settings](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/configgrpc/README.md), [collector HTTP settings](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/confighttp/README.md), [grpc-go `MaxRecvMsgSize`](https://pkg.go.dev/google.golang.org/grpc#MaxRecvMsgSize), [Prometheus functions](https://prometheus.io/docs/prometheus/latest/querying/functions/), [Prometheus alerting rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/), [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html), [GitHub token formats](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github), [detect-secrets hex entropy plugin](https://github.com/Yelp/detect-secrets/blob/master/detect_secrets/plugins/high_entropy_strings.py).
