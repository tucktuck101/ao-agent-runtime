# Operations specification

Closes the operational faults found in the two adversarial reviews: Budgets and accounting, migrations and upgrades, TLS and identity operations, secret scrubbing, MCP tool declarations, and observability. Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md). Findings are cited by ID: `CX-`/`FB-` from round 1 ([ledger](../reviews/rebuttal-ledger.md)), `CX2-`/`FB2-` from round 2 ([Codex](../reviews/codex-critique-2.md), [Fable](../reviews/fable-critique-2.md)). "Condition" means a closing condition the critic attached in the ledger; the ledger's "Scope change" and "Maintainer decisions after the review" are adopted, and [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) overrides older documents.

Nothing here is implemented. Names of tables, endpoints, CLI flags and files are indicative; the owner of each component finalises them in code. External facts were checked against the sources linked in [Sources](#sources); anything not checked is tagged `[INFERENCE]` or `[UNVERIFIED]`.

## 0. Scope, assumptions and decisions applied

### 0.1 What this document owns

| § | Area | Findings it closes |
|---|---|---|
| 1 | Budgets and accounting; capacity-derived defaults; the shared provider rate limiter | CX-10, FB-12, FB-23 (pricing, maintenance share), FB2-08 (Budget and provider-limit parts) |
| 2 | Migrations, upgrades, shutdown drain | CX-15, FB-13, CX-18, FB-20, FB-21 (DDL placement) |
| 3 | TLS, identity and operator principals (compose) | FB2-26, CX-19, FB-14 (secret parts), FB2-15 (identity model) |
| 4 | Secret scrubbing | FB2-23, FB-11 (scrubbing parts) |
| 5 | MCP and tool declarations | FB2-24, FB-15 (declaration parts) |
| 6 | Observability operations, including the run viewer | FB-19, CX-17, FB-23 (visibility part), FB2-25 |
| 7 | Acceptance criteria for `docs/design/data-platform.md` (backup, restore, cluster governance) | CX2-01, CX2-04, CX2-05, FB2-07, FB2-09 (requirements only) |

### 0.2 Interfaces assumed from other specifications

These belong to other owners. If their final shape differs, only the names here change.

| Assumed interface | Used in | Source of the assumption |
|---|---|---|
| A **process incarnation**: a Harness process registers with its data service and receives an `incarnation_id`. Work-item claims, epochs and reservations belong to an incarnation. There is no wall-clock lease expiry and no ownership heartbeat. A new registration fences the previous incarnation (its next write returns 409) and takes over its open claims in the same transaction. A clean shutdown retires its incarnation, so the successor resumes without counting a crash. | §1.9, §2.6 | FB2-13's fix, replacing the 5-minute lease and the lease-expiry suspension of FB-13 |
| The journal, claim epochs and fencing (CX-01, FB-03) | §1.9, §2.6 | Round-1 fixes, unchanged |
| Operator API with operator credentials the agent never holds; `ao` CLI as its client | §1.8, §3, §5 | Maintainer decision 5 |
| Tool policy runs in the Harness and reads declarations as read-only input | §5 | Ledger FB-02, FB-15 |
| One data service for the whole platform, one Postgres server with a database per agent, behind PgBouncer ("Topology A", maintainer decision 4); [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) and [ADR-0018](../adr/0018-one-data-platform-per-factory.md) record it | all | Maintainer decision after the first version of this document |
| [data-platform.md](data-platform.md) owns backup and restore, cluster resource governance, PgBouncer and Postgres configuration, and the placement of platform-level state (credential registry, principals, run directory, limiter configuration) | §1.15, §2.11, §3, §6.8, §7 | Maintainer decision 4 |
| A **broker** (credential broker plus egress proxy) holds effect credentials and is the only process with a route out; the Harness and the tool runner hold none | §3.7, §4.6, §5 | [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker), [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md) |
| Tool runner slots (one container per slot, no route of their own), persistent workspace areas and per-Run scratch | §4.6, §5.6 | [execution.md §1, §2](execution.md#1-tool-runner), [ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md) |
| Credential kinds `service`, `relay` and `internal`, principals and roles | §3.6, §3.6a | [orchestration-and-operators.md §1.2, §8](orchestration-and-operators.md#12-credential-kinds); data-platform.md §4.2 |

### 0.3 Decisions that were pending and are settled

| Was pending | Settled as | Effect here |
|---|---|---|
| Trust model shape (FB2-01) | Trust gates sinks; provenance on every entry ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)) | §4 (scrubbing) and §5 (declarations) do not read a Run's exposure; policy consumes them |
| Trust across agents via the orchestrator (CX2-02, FB2-02) | Ceilings and attestations ([orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents)) | §6.6: spans carry origin identifiers, not trust decisions |
| Egress through a credential-injecting proxy (FB2-03); where stdio MCP servers run | The broker; stdio MCP servers in their own containers on per-slot networks (ADR-0017, ADR-0020) | §4.6, §5.6 |
| Credential broker for effect credentials (FB2-04) | The broker holds them | §3.7, §4.6 |
| Data-platform document: backup, restore, cluster governance, Postgres version | [data-platform.md](data-platform.md) | §7 is its acceptance criteria, met there; the Postgres major version is chosen on merit (§2.9) |
| Workspace model (FB2-11) | [execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch) | Credentials never live in a workspace (§4.6) |
| Server-side plugins (FB2-21) | None; a per-agent document store instead | §2.8 |
| Roadmap order (FB2-18, FB2-19) | [docs/roadmap.md](../roadmap.md), M0.5 to M8 | §8.3 |

### 0.4 Decisions taken after the first version of this document

| Decision | Effect here |
|---|---|
| 1. Capacity per agent: up to 500 Runs a day, about 20 model calls per Run, 10,000 model calls a day, 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents per platform; a shared rate limiter per provider account; **no daily Budget unless the operator sets one** | Replaces the placeholder Budget defaults (§1.14) and adds the shared limiter (§1.15). These are the targets of ADR-0015 as amended |
| 2. A read-only viewer endpoint on the data service, `/viewer/runs/{run_id}`, showing exactly what was sent to and received from the provider, authenticated per operator principal, every view audited, linked from traces | §6.8; closes FB2-25 |
| 3. Individual operator principals; service credentials scoped and never able to approve | §3.6a |
| 4. Topology A: one data service, one Postgres with a database per agent behind PgBouncer; `data-platform.md` owns backup and cluster governance | §2.11, §3.2, §7 |

## 1. Budgets and accounting

**Guarantee, stated exactly.** For every Budget scope, spend charged to it never exceeds its limit *under the configured price table*, provided the input-token bound holds (§1.5, with violations measured). It is a cap under a configured price schedule, not the provider's invoice. Spend whose outcome is unknown is charged at its worst case, marked estimated and reconciled later (§1.8). The reservation is a limit the provider enforces through `max_tokens`, not an estimate that may be exceeded.

### 1.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| CX-10 | Durable attempt record with a reservation from a versioned price table before sending | §1.3, §1.5 |
| CX-10 | Harness-owned retries | §1.7 |
| CX-10 | Unknown outcomes settled at the full amount; dead-owner reservations settled | §1.6, §1.9 |
| CX-10 | Time zone per agent; midnight boundary | §1.10 |
| CX-10 | Covers every model and embedding call | §1.4 (purposes), §1.12 |
| CX-10 | Reservation checks all applicable limits atomically before sending | §1.5 step 4 |
| CX-10 | Settlement idempotent across recovery and late responses | §1.6 |
| CX-10 | Bounds provider-enforced output limits and all billable input types | §1.5, §1.2 |
| CX-10 | Described as a cap under the configured schedule, not the invoice | Guarantee above |
| FB-12 | Each call's `max_tokens` derived from the remaining Budget | §1.5 |
| FB-12 | Rows settled at the full amount marked estimated and reconciled | §1.6, §1.8 |
| FB-12 | A model missing from the price table is refused | §1.2 |
| FB-12 | Release of an unused maintenance share; behaviour once the backlog passes the alert | §1.11 |
| FB-23 | Embedding model in the price table; backfill charged to a Budget | §1.12 |
| Maintainer decision 3 | Protected floor, release at a set local time, 24-hour backlog alert, optional temporary increase | §1.11 |
| FB2-08 | Budget defaults derived from the stated workload, not placeholders | §1.14 |
| FB2-08 | A shared limiter for provider rate limits across agents | §1.15 |

### 1.2 Price table

Prices are an operator-owned input. The agent and its Application cannot change them, because an agent that controls its own prices controls its own spend. The file is `prices.yaml` (name indicative), loaded by `ao deploy` through the operator API into immutable, hash-addressed versions.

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
    input_bound: { source: provider_count, factor: 1.10, bytes_fallback_tokens_per_byte: 1.0 }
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

1. **Refusal.** A model or embedding model not in the table is refused at three points: `ao deploy` (configuration validation), Harness start, and call time (the call is not sent; the Run stops with stop reason `error` and detail `unpriced_model`). There is no default price and no "zero because unknown".
2. **Serving model.** The attempt records the model the response reports. If it is not in `serving_ids`, settlement uses the requested model's row at the highest tier and raises `ao_budget_price_mismatch_total`. If the provider supports a mid-stream server-side fallback to another model (the streaming docs describe one, [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming)), the adapter does not enable it unless the table prices every possible serving model; the reservation then uses the highest price among them.
3. **Reservation uses the worst-case rate per token** across the categories a request could incur: `max(input, cache_write for the configured cache_ttl)` for every input token, plus the highest applicable tier given the input bound (not the actual), times modifiers that are configured on. The cache TTL is configured per source and defaults to 5 minutes (FB-26).
4. **Output bound proof.** A model is usable under a Budget only if its adapter declares `output_bound_enforced: true`. For Anthropic, `max_tokens` is the hard limit and thinking tokens count toward it ([extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)). For OpenAI, the reasoning guide's example treats running out of reasoning as hitting `max_output_tokens` ([reasoning](https://platform.openai.com/docs/guides/reasoning.md)). An OpenAI-compatible server that ignores the limit, or whose limit excludes hidden reasoning, does not get the flag and is refused for budgeted work.
5. **Missing usage is unknown, not zero.** An OpenAI-compatible stream only reports usage when `stream_options.include_usage` is set ([chat completions](https://platform.openai.com/docs/api-reference/chat/create)); the adapter always sets it. A completed response without a usage block is treated as an unknown outcome (§1.6), which fixes the "records zero cost" hole in FB-12.
6. **Versions.** Each attempt pins the `price_version` current at reservation time. A new version affects only new attempts. `ao deploy` records the seed's `valid_as_of`; `ao_price_table_age_seconds` drives an alert at 90 days, because vendors change prices and multipliers per model.
7. **Money type.** Integer nano-dollars (1e-9 USD). Cost of a line is `ceil(tokens * nano_usd_per_token * modifier)`, rounding up, so rounding can only overstate.
8. **Operator ceilings.** `grants.yaml` may carry `budget_ceilings` that clamp the values in `agent.yaml`. The effective limit is the minimum, so an Application cannot raise its own Budget.

### 1.3 Data model (per agent database)

Indicative DDL; the data-service owner finalises names and types. Every row is written only through data-service operations (TD-5), never by the Harness directly.

```sql
price_versions(id, content_sha256 unique, loaded_at, loaded_by, valid_as_of, body jsonb);

budget_scopes(                         -- one row per scope per local day
  scope_kind text,                     -- 'agent' | 'objective' | 'schedule' | 'run' | 'maintenance'
  scope_id   text,                     -- '' for agent and maintenance
  local_day  date,                     -- in the agent's time zone
  limit_nusd bigint,
  spent_nusd bigint default 0,         -- includes estimated charges
  reserved_nusd bigint default 0,      -- open attempts not yet settled
  estimated_nusd bigint default 0,     -- portion of spent that is unreconciled
  primary key (scope_kind, scope_id, local_day));   -- 'run' rows use local_day = the Run's start day

attempts(
  attempt_id uuid primary key,         -- minted by the Harness; also the idempotency key
  call_id uuid,                        -- the logical call this attempt belongs to
  attempt_no int,
  purpose text,                        -- run_turn | compaction | evaluator | extraction | consolidation
                                       -- | reflect | embed_recall | embed_maintenance | embed_backfill
  run_id uuid null, work_item_id uuid null, objective_id text null, schedule_id text null,
  incarnation_id uuid, claim_epoch bigint null,
  provider text, model_requested text, model_served text null,
  price_version int references price_versions,
  input_bound_tokens bigint, max_tokens_granted int, max_tokens_requested int,
  reserved_nusd bigint,
  state text,                          -- see §1.4
  local_day date,                      -- fixed at reservation
  reserved_at timestamptz, settled_at timestamptz null,
  usage jsonb null,                    -- as reported by the provider
  charged_nusd bigint null, estimated bool default false,
  reconcile_state text null,           -- null | pending | matched | adjusted
  provider_request_id text null, outcome text null);
```

`attempts` is partitioned by month like Session entries and kept one year, rolled up into daily totals after 90 days (requirements §6).

### 1.4 Attempt state machine

Every model call and embedding call is one or more **attempts**. `purpose` names the caller, so every billable call has a record: Run turns, compaction, `done_when` evaluators, extraction, consolidation, `reflect`, recall embeddings, maintenance embeddings, and embedding backfill.

```mermaid
stateDiagram-v2
    [*] --> reserved: reserve (durable, before bytes are written)
    reserved --> released: Harness proves nothing was sent, or a whitelisted unbilled error
    reserved --> settled: complete response with usage
    reserved --> settled_estimated: unknown outcome, owner dead, or timeout
    settled_estimated --> settled_actual: late response with usage (once)
    settled_estimated --> reconciled: provider usage report (once)
    released --> [*]
    settled --> [*]
    settled_actual --> [*]
    reconciled --> [*]
```

There is no separate "sent" state. `reserved` already means "may have been sent": a crash between reserve and send costs one phantom charge, which reconciliation later returns. That saves a round trip per call.

**Transitions are compare-and-set** on `state` inside the transaction, keyed by `attempt_id`, so replays are no-ops:

| From | Event | To | Charge |
|---|---|---|---|
| `reserved` | Complete response with usage | `settled` | Actual cost from usage under the pinned price version |
| `reserved` | Request body not fully written (DNS, connect or TLS failure before the first byte flushed), or an HTTP status in the adapter's `unbilled_statuses` (default 400, 401, 403, 404, 413, 422, 429) with a parsed error body, received before any stream event | `released` | 0 |
| `reserved` | Anything else: timeout, connection reset after the body was written, 5xx or 529, stream broken mid-way, response without usage, owner incarnation ended | `settled_estimated` | `min(reserved, bound from observed partial usage)`, see below |
| `settled_estimated` | Late response with usage arrives, or recovery reads the provider result | `settled_actual` | Actual; the delta (possibly negative) is applied to the scope rows of the attempt's `local_day` |
| `settled_estimated` | Provider usage report matches (§1.8) | `reconciled` | Allocated cost; delta applied likewise |

*Partial observation.* If a stream delivered `message_start` (which carries input usage, per the [streaming docs](https://platform.claude.com/docs/en/build-with-claude/streaming)) but broke before the final `message_delta`, the estimated charge is the actual input cost plus the output cost at `max_tokens_granted`, which is at most the reservation. Without any usage observation it is the full reservation. The statuses treated as unbilled are a policy of the adapter, not a provider guarantee `[UNVERIFIED]`; a wrong guess is bounded by reconciliation.

### 1.5 Reservation: `max_tokens` derived from the remaining Budget

One data-service operation, `POST /v1/budget/reserve`, in one transaction. Inputs: `attempt_id`, `purpose`, `model`, the owner (`incarnation_id`, `claim_epoch`), the scopes that apply, the input bound, the requested output limit.

1. **Fence.** Verify the incarnation and, for Run-scoped calls, the claim epoch (409 on mismatch).
2. **Idempotency.** If `attempt_id` exists, return its stored reservation unchanged.
3. **Price and admission.** Select the current `price_version`; refuse an unpriced model (`unpriced_model`) or an adapter without `output_bound_enforced`. Then ask the shared limiter (§1.15) to admit the attempt, debiting `requested_max_tokens` as its output estimate. If the limiter cannot admit it now, the operation returns `202 {status: "queued", ticket, retry_after_ms}` **without touching any Budget row**, so no money is held while the call waits; the Harness repeats the call with the same `attempt_id` and `ticket`. After admission, step 5 reduces the output debit to `granted`; if the Budget refuses, the debit is returned in full.
4. **Lock and check all scopes atomically.** The scopes are the Run, the day for the agent, and, when present, the Objective and schedule (maintenance calls use the agent day and the `maintenance` pool instead). `SELECT … FOR UPDATE` on the `budget_scopes` rows in a fixed order (kind, then id) to avoid deadlocks. Compute

   ```
   remaining(scope)  = limit - spent - reserved                  (floors per §1.11 applied to run-side scopes)
   input_cost        = input_bound_tokens * worst_case_input_rate + per_request_fixed
   headroom          = min over scopes of remaining(scope) - input_cost
   granted           = min(requested_max_tokens, model.max_output_tokens,
                           call.max_output_tokens,
                           floor(headroom / output_rate))
   ```
5. **Refuse or grant.** If `granted < min_output_tokens[purpose]` (defaults: `run_turn` 1,024, `compaction` 2,048, `extraction` 2,048, `evaluator` 512), refuse with `budget_exhausted(scope)`. Otherwise `reserved = input_cost + granted * output_rate`, add it to `reserved_nusd` on every scope row, insert the attempt in `reserved`, commit.
6. **Return** `{price_version, max_tokens_granted, reserved}`. The Harness sets the request's `max_tokens` (and any thinking budget, which must be below it) to `granted`. The provider therefore cannot bill more output than reserved.

**Worked example** (illustrative prices: input worst case 2,500 nano-USD per token, output 10,000). Run remaining $0.40 = 400,000,000; daily remaining $5.00. Input bound 60,000 tokens costs 150,000,000. Headroom 250,000,000, so `granted = min(32,000 requested, 25,000)` = 25,000. Reservation = 150,000,000 + 250,000,000 = 400,000,000. The model returns at most 25,000 output tokens. If it was cut short, the stop reason is `max_tokens` and `granted < requested`: the entry records `truncated_by_budget`, an incomplete `tool_use` block is discarded and never executed, and the Run stops with stop reason `budget`.

**Input bound (all billable input types).** The reservation must bound every billable input: text, tool definitions, system prompt, images, documents, cached prefix. Per adapter:

- *Provider count when available.* Anthropic's token-counting endpoint is free but rate-limited (5,000 requests per minute on the Start tier), is specific to the model (tokenizers differ), and is an estimate ([token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting)). Use `count * factor` with `factor >= 1.10` from the price table.
- *Incremental.* After the first turn of a Run, `bound = previous actual prompt tokens (input + cache reads + cache writes) + delta_bytes * bytes_fallback_tokens_per_byte`, with a full recount at Run start and after each compaction or Context reset. The previous response's usage is exact for the prefix.
- *Fallback when counting is unavailable.* One token per UTF-8 byte of text (deliberately loose) plus the per-item maximum for images and documents from the price table. A loose bound shrinks `granted`; it never disables the guarantee.
- *Verification.* At settlement, `actual_prompt_tokens > input_bound_tokens` increments `ao_budget_bound_violation_total`, charges the actual (which may exceed the reservation; the overrun is recorded on the scope), and alerts. The guarantee holds up to such violations, which are therefore measured and alerted rather than assumed away.

**Scopes without a daily limit.** The agent-day scope exists only when `daily.agent_usd` is set (the default is no daily limit, §1.14). Without it the scopes are the Run and, when present, the Objective and schedule; maintenance calls then have no daily floor (§1.11) and are bounded by their own pool settings only.

**Starvation limits.** Because `granted` depends on the remaining amount, one Run's reservation could starve concurrent Runs. Three bounds apply:

- `call.max_output_tokens` (default 8,192) caps any one reservation;
- worst-case open reservations are bounded by `(max_concurrent_runs + 2) * max_call_cost`, where 2 is the maintenance worker and the embedding path: 6 calls at the stated workload (§1.14);
- where a daily limit is set, `ao deploy` warns when `daily.agent_usd < 3 * that bound` and refuses when it is below 1 times the bound, because the daily limit could then be consumed by reservations alone. At a $50 limit this holds while `max_call_cost` stays under about $2.77.

**Tail effect of a daily cap (only where one is set).** Late in the day, open reservations can hold up to that bound while still unspent, so calls then get a smaller `max_tokens` or are refused. Illustration with the prices of the worked example below, but cache-write input: an input bound of 100,000 tokens at 3,750 nano-USD plus 8,192 output tokens at 15,000 is about $0.50 per call, so six calls hold about $3.00, 6% of a $50 limit.

**Run-scope Budgets.** `max_cost_usd` is the `run` scope. `max_turns` and `max_minutes` are not money and are enforced by the loop; the Run's wall-clock Budget is paused while the Run is parked or the Harness is in the outage pause of §2.6.

### 1.6 Settlement, unknown outcomes and idempotency

Settlement is carried by the data-service operation that already commits the model-call Session entry: `POST /v1/runs/{id}/entries` with a `settle` section (TD-5). The spend row and the Session entry therefore commit together (requirements §6 atomicity). Maintenance and embedding calls settle through `POST /v1/budget/attempts/{id}/settle`.

- **Idempotent.** `settle` is a compare-and-set from `reserved` (or from `settled_estimated` for a late response). A replay after a retry, a crash or recovery returns the stored result.
- **Precedence of evidence:** actual usage from a response, then a provider usage report, then the estimate. A lower-precedence result never overwrites a higher one.
- **Charge application.** On settlement the scope rows move `reserved_nusd` down by the reservation and `spent_nusd` up by the charge. `estimated_nusd` goes up for estimated charges and down again on correction.
- **Estimated is visible.** `/status` shows the estimated share of today's spend; `ao_budget_day_estimated_usd` is exported.
- **Unknown stays charged until corrected.** An unknown outcome never turns into available money on its own. It is released only by actual usage or by reconciliation that proves a lower cost (§1.8).

### 1.7 Retries are Harness-owned

Both official Python SDKs retry by default: `DEFAULT_MAX_RETRIES = 2` in [anthropic-sdk-python](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_constants.py) and in [openai-python](https://github.com/openai/openai-python/blob/main/src/openai/_constants.py). Adapters construct clients with `max_retries=0`, so no network attempt exists that the ledger did not see.

- Each network try is its own attempt (`attempt_no` increments, a new `attempt_id`, a new reservation). A retry after an unknown attempt reserves again while the first stays charged.
- Retry policy per logical call: at most 3 attempts; exponential backoff with jitter; honour `retry-after`. A 429 is `released` (unbilled whitelist) and does not count against the unknown breaker. The adapter also reports every 429 to the shared limiter (§1.15), which applies a cool-down to the whole account for all agents; a spend-cap 429 is a different case (§1.15.5).
- **Unknown-outcome circuit breaker.** After 3 `settled_estimated` attempts within 5 minutes for the same provider, the Harness stops issuing calls to that provider for 10 minutes, raises `ao_budget_provider_breaker_open`, and parks work that needs the model rather than burning the day on phantom charges during an outage. This closes the "repeat during an outage" scenario in CX-10 even though each unknown is charged.
- Compaction, evaluator and extraction calls use the same path and the same limits.

### 1.8 Reconciliation

Reconciliation turns estimated charges into actual ones, using provider-side usage data.

- **Source.** Where the provider offers a usage report, an operator-side job reads it. For Anthropic that is the Usage and Cost API (`/v1/organizations/usage_report/messages` and `/cost_report`), which needs an Admin API key and is documented as legacy in favour of a newer analytics API ([usage and cost](https://platform.claude.com/docs/en/manage-claude/usage-cost-api)). The Admin key is an operator credential: the Harness never holds it, and the data service never calls a provider (TD-17). The job runs in `ao budget reconcile` (or from the orchestrator) and posts results through the operator API.
- **Granularity and freshness.** The reports aggregate by time bucket, model and API key or workspace, not per request, and data typically appears about 30 minutes after the call, possibly later. Cost data is daily in UTC. So reconciliation works on aggregates, and only for buckets older than a `reconcile_after` delay (default 2 hours; daily cost reports wait for the UTC day to end).
- **One provider key per agent.** `ao deploy` requires a dedicated provider key or workspace per agent, so the aggregate is attributable. A shared key makes attribution impossible and reconciliation is then `unavailable` for that agent.
- **Method.** For each (key, model, bucket): `implied_unknown = provider_reported_cost - sum(actual-settled cost in that bucket)`. Compare with `sum(estimated charges in that bucket)`:
  - `implied_unknown <= estimated`: if it is 0, release every estimated attempt of the bucket at zero; otherwise allocate it across them pro rata to their reservations (each capped at its own reservation), mark them `reconciled`, and apply the (usually negative) delta to the scope rows of each attempt's `local_day`. Bucket and day boundaries differ (UTC hour versus agent-local day), so adjustments always go to the attempt's own `local_day`.
  - `implied_unknown > estimated`: unattributed spend exists on this key (a shared key or a leaked key). No adjustment; raise `ao_budget_unattributed_spend_usd` and an alert. The excess is not charged to the agent's Budget automatically; the operator decides.
- **No source.** For providers with no usage report (many OpenAI-compatible servers), estimates stay estimated, the Budget stays conservative, and the alert on the estimated share (§6.4) tells the operator.
- **Post-restore.** After a restore the day's spend is unknown beyond the checkpoint. The restore procedure sets the restored day's remaining Budget to zero until the operator runs a reconciliation or explicitly accepts a spend floor (§7, R-B4).

### 1.9 Dead owners, takeover and recovery

With process-incarnation ownership (§0.2) the settlement of dead-owner reservations is part of the takeover transaction:

1. A new incarnation registers.
2. In the same transaction, every attempt of every earlier incarnation in `reserved` becomes `settled_estimated` at its reservation (or at the partial-observation bound, if the Harness recorded one), and the scope rows are adjusted.
3. A clean shutdown (§2.6) first settles its own attempts, so a clean retire leaves no estimated charges.

No timer and no expiry sweep exist. A stuck-but-alive incarnation keeps its reservations until a successor registers, which is the same event that fences it. Late responses from the old process are impossible after that, because it is fenced and cannot write; a late *provider* response to a lost connection never reaches anyone, which is why unknown outcomes cannot be corrected by the old owner and need reconciliation.

### 1.10 Time zone and midnight

- `timezone` (IANA name) is an agent setting in `agent.yaml`; it defaults to UTC. The data service computes `local_day` with `now() AT TIME ZONE tz` at reservation, using the database clock (TD-16).
- An attempt belongs to the day of its reservation and keeps that `local_day` through settlement, late correction and reconciliation, even if it settles after midnight.
- Reservations never roll over. A call reserved at 23:59:58 and settled at 00:00:03 is charged to the earlier day; the new day starts with a clean `reserved_nusd`.
- Daylight-saving transitions give days of 23 or 25 hours. The limit is per calendar day, not per 24 hours.
- A configuration change of the limit during the day updates today's row; lowering it below `spent + reserved` makes `remaining` negative and refuses new reservations until the day ends.

### 1.11 Maintenance floor (maintainer decision 3)

Memory upkeep (extraction, consolidation, embedding of new Facts, embedding backfill) draws from a protected floor so that Runs cannot starve it, and Runs cannot be starved by it.

**Applies only to an agent with a daily limit.** With no daily limit (the default) there is no daily amount to protect or to be starved of: `L` is undefined, `F` is 0, and maintenance and Runs are bounded only by their own Run and pool settings. The backlog alert below still applies.

Definitions, per local day: `L` = daily agent limit, `F = floor_pct * L` (+ any active boost), `M` = maintenance spent + reserved, `R` = run-side spent + reserved (Run turns, compaction, evaluators, recall embeddings, `reflect`).

- **Run-side admission:** `R_after + max(M, F_eff) <= L`, where `F_eff = F` before `release_at` (agent-local time) and `0` after it. So until `release_at` the unspent floor is untouchable by Runs; after it, whatever maintenance has not used is released to Runs.
- **Maintenance admission:** `M_after <= F` and `R + M_after <= L`. Maintenance never exceeds its floor in one day, and never exceeds the day.
- **Release is computed at reservation time**, not by a timer, so it is exact, idempotent and daylight-saving safe.
- **Defaults and settings:** `floor_pct: 10`, `release_at: "18:00"`, `boost_max_pct: 30`.
- **Temporary increase.** `ao budget memory-boost --pct 20 --until <timestamp> --reason <text>` through the operator API: audited, requires an expiry, capped at `boost_max_pct`, one active boost at a time. It raises `F` for the days it covers.
- **Backlog alert.** The backlog is pending extraction and consolidation jobs. The data service tracks `backlog_over_threshold_since` (set when `pending_jobs > threshold` or the oldest job is older than `max_age`; cleared when both are below). `ao_memory_backlog_over_threshold_seconds` is exported. The alert fires when it exceeds 24 hours.
- **What happens when it fires.** Nothing spends automatically. The alert, `/status` (`memory: degraded`) and the metric tell the operator, who can boost. Jobs are never dropped (nothing is deleted automatically, ADR-0015). Job order is extraction first, then consolidation, then backfill. If the floor cannot fund a job's `min_output_tokens`, the job stays pending without an error and is retried at the next local day.
- **Where it does not apply.** Recall-time embeddings and `reflect` loops belong to the calling Run's Budget. With Memory switched off, or with no daily limit, `F` is 0.

### 1.12 Embedding calls

The embedding model has a `kind: embedding` row with `embedding_input` rates and `max_input_tokens`. An embedding attempt has no output, so `reserved = input_bound * rate`. Text beyond `max_input_tokens` is chunked or truncated deterministically before the bound is computed.

- Recall queries are charged to the Run (`embed_recall`); new-Fact embedding to the maintenance pool (`embed_maintenance`).
- **Backfill** after enabling the semantic channel or switching embedding models is charged to the maintenance pool (`embed_backfill`) and throttled by the floor. The semantic channel stays off until backfill completes; `/status` and `ao_memory_channel_enabled{channel="semantic"}` show it (FB-23).
- **Second-vendor data flow.** Embedding sends the text of Facts and queries to the embedding endpoint, which may be another vendor from the chat model. That content leaves the deletion boundary exactly as provider calls do; maintainer decision 8 already lists "data already sent to providers" as an erasure exclusion. `agent.yaml` therefore names the embedding provider explicitly (§8.2).

### 1.13 Failure handling

| Failure | Behaviour |
|---|---|
| Data service unreachable at reserve time | No call is sent. The Run pauses within the outage window (§2.6). A call is never sent without a durable reservation |
| Data service unreachable at settle time | The Harness holds the settlement in memory and retries with the same idempotency key within the window. If the Harness dies first, recovery settles the attempt as estimated |
| Reservation succeeded, process killed before sending | Settled as estimated on takeover; reconciliation returns it |
| Provider returns usage inconsistent with the bound | `ao_budget_bound_violation_total`, charge actual, alert |
| Price table replaced mid-day | New version affects new attempts only; open attempts keep theirs |
| Clock change | All timestamps and days come from the database clock (TD-16) |
| Budget scope row missing for a new day | Created by the first reservation of the day in the same transaction, with the limit from the active configuration version |

### 1.14 Capacity-derived defaults (maintainer decision 1)

The placeholder defaults are replaced by values derived from the stated workload. Derived values are arithmetic on the stated ones; anything depending on call latency or model prices is marked `[INFERENCE]`.

| Quantity | Value | Derivation |
|---|---|---|
| Runs per agent per day | 500 | Stated |
| Model calls per Run | about 20 | Stated |
| Model calls per agent per day | 10,000 | 500 x 20 |
| Concurrent Runs per agent | 4 | `max_concurrent_runs` |
| Trigger bursts per agent | 10 a second | Stated; 600 Work items per minute of burst (queueing and shedding belong to the intake spec) |
| Agents per platform | 20 | Stated |
| Model calls per platform per day | 200,000 | 20 x 10,000 |
| Mean platform call rate | 2.3 a second (139 a minute) | 200,000 / 86,400 |
| Callers in flight, upper bound | 120 | 20 x (4 Runs + maintenance worker + embedding path); this also bounds the limiter queue (§1.15.4) |
| Peak call rate, upper bound | 120 / mean call latency, for example 12 a second at 10 s `[INFERENCE]` | Each caller has one call in flight |
| Daily Budget per agent | none by default; an operator may set `daily.agent_usd` | Decision: an agent has no daily cap until one is set (§1.5 describes the cap when it is) |
| Mean spend per call at the assumed price | about $0.0105 `[INFERENCE]` | 10,000 cached input tokens and 500 output tokens at the Sonnet-class prices FB2-08 cites |
| Mean spend per Run at the assumed price | about $0.21 `[INFERENCE]` | 20 x $0.0105 |
| Spend per agent per day, no cap | about $105 `[INFERENCE]` | 10,000 x $0.0105, or 500 x $0.21 |
| Spend per platform per day, no cap | about $2,100 `[INFERENCE]` | 20 x $105; unbounded by the platform unless daily limits are set |
| Memory floor | none without a daily limit; 10% of the limit with one (§1.11) | A $50 limit would give $5 a day |
| Session bytes per agent per day | 25 to 250 MB | 500 Runs x the 50 to 500 KB per Run in requirements §2 |
| Session bytes per platform per year | 0.18 to 1.8 TB | 20 agents x the above x 365; viewer payloads (§6.8) come on top |

**Defaults that replace the placeholders** (`agent.yaml`, §8.2): no `daily.agent_usd`; `run.max_cost_usd: 0.50` (about 2.4 times the mean Run at the assumed price); `run.max_turns: 40` (twice the mean number of calls); `run.max_minutes: 30`; `call.max_output_tokens: 8192`. They are example defaults the operator tunes. The per-Run cap is enforced exactly as §1.5 describes; a daily cap is enforced the same way when the operator sets one.

**What the absence of a daily cap means at this workload.** Only the per-Run cap and any provider-side spend cap bound spend: at the assumed call of FB2-08 (about $0.0105 a call) an agent at the stated workload costs about $105 a day and twenty agents about $2,100 `[INFERENCE]`. An operator who wants a daily cap sets `daily.agent_usd`. A daily cap holds only if the mean call costs at most the limit divided by 10,000 calls: a $50 limit would stop work after roughly 4,760 calls, about 238 Runs at the assumed price `[INFERENCE]`, so the model, caching and call count should be sized so the cap is not the normal limiter. When a daily scope refuses a reservation (`budget_exhausted(agent_day)`), Runs in progress stop with stop reason `budget`, queued Work items wait for the next local day, schedules apply their missed-run policy, and the operator receives one `alert` Outcome per day, not one per refusal. The memory floor (§1.11) stays available for maintenance until it is spent.

### 1.15 Shared provider rate limiter (maintainer decision 1)

Twenty agents draw on one provider account. Provider limits are per account, so per-agent limits do not protect the account, and independent retries from twenty agents amplify an overload. FB2-08 found that nothing shared existed. This section specifies it.

**1.15.1 What is limited.** For Anthropic, rate limits are requests per minute (RPM), input tokens per minute (ITPM) and output tokens per minute (OTPM) for each model class, enforced as a token bucket, so capacity replenishes continuously; the default ITPM counts uncached input (including cache writes) and is estimated at the start of a request and adjusted afterwards; a sharp increase or a burst within a few seconds can draw a 429 even under the limits ("ramp limits"); a workspace can be given lower limits than the organisation; and a 429 carries `retry-after` except the spend-cap 429, which never does and is distinguished by `error.details.error_code = enforced_spend_limit_reached` ([rate limits](https://platform.claude.com/docs/en/api/rate-limits)). The limiter models those dimensions and takes its numbers from operator configuration, not from this document.

**1.15.2 Where it lives.** In the platform data service, in memory, as a component beside the Budget reservation. Reasons: (a) it must see every agent's calls, and the data service is the one process that does (Topology A); (b) per-agent databases cannot hold shared state, and putting rate-limit state into a database would add a write to every model call; (c) a limiter in the Harness would be bypassable by a compromised Harness, so a provider-side backstop is also configured (§1.15.8). Its **configuration** is operator-owned and loaded by `ao deploy` into the platform's control schema (placement: `data-platform.md`). Its **state** is not persisted (§1.15.7).

```yaml
# providers.yaml (operator-owned; limits below are illustrative, take yours from the provider console)
accounts:
  anthropic-main:
    provider: anthropic
    model_classes:
      sonnet: { models: [claude-sonnet-4-6], rpm: 1000, itpm: 450000, otpm: 90000 }
      haiku:  { models: [claude-haiku-4-5],  rpm: 2000, itpm: 900000, otpm: 180000 }
    burst_seconds: 5            # bucket depth in seconds of rate, to stay clear of ramp limits
    background_share: 0.10      # reserved for maintenance work (matches the memory floor)
    max_wait: { interactive: 120s, background: 30m, embed_recall: 10s }
    agents:
      research-agent: { weight: 1, workspace: wrkspc_example }
```

A model without a configured class on its account is refused (`limits_unconfigured`), as an unpriced model is; there is no unlimited default.

**1.15.3 Protocol.** Admission is step 3 of the reservation (§1.5). The debit is a vector `(requests, uncached_input_tokens, output_tokens)`: one request; the uncached input estimate (new tokens since the previous attempt of the Run plus expected cache writes; the full input bound on a Run's first call); and `requested_max_tokens`. Settlement returns the difference between the debit and the actual usage (never more than was debited). An attempt that is `settled_estimated` keeps its debit, because the provider may have counted it. A granted permit that is never settled stops being refundable after `request_timeout + 30 s`. The bucket for each dimension holds `burst_seconds` of rate.

**1.15.4 Fairness between agents.** Admission is weighted fair queueing on the dominant share ([dominant resource fairness](https://www.usenix.org/legacy/event/nsdi11/tech/full_papers/Ghodsi.pdf), applied to the three rate dimensions of one account and model class):

- *Queues.* Each `(account, model_class)` has one FIFO per agent and per class (`interactive`: Run turns, evaluators, recall embeddings; `background`: extraction, consolidation, embedding backfill). The total queue length is bounded by the number of callers in flight, 120 at the stated workload (§1.14), because each caller has at most one call waiting.
- *Cost and order.* A request's cost is `d = max(1/rpm, uncached_input/itpm, output/otpm)`, the fraction of a minute of its tightest dimension. Each agent has a finish tag `F = max(V, F_previous) + d / weight`, where `V` is the virtual time of the account. The head request with the smallest `F` is admitted when every bucket can cover it. A blocked head is not skipped, so large requests cannot be starved.
- *Weights* come from `providers.yaml` and default to 1; the platform operator sets them.
- *Classes.* `interactive` is served before `background`, except that `background_share` (10%) of each dimension is a separate bucket usable only by background work, so maintenance cannot be starved by busy Runs and cannot starve them. Capacity is work-conserving: an idle agent's share and an unused reserve are lent out immediately and returned as soon as their owner queues again.
- *Properties* `[INFERENCE: standard weighted-fair-queueing results, not yet measured here]`: any backlogged agent receives at least `weight / sum of backlogged weights` of the account's capacity over a window of a minute or more; an agent below its share is delayed by at most about one head-of-line cost per other backlogged agent; and the aggregate admitted rate never exceeds the effective account rate, because there is one admission point. The abusive-agent load test (R-G6) must show these.

**1.15.5 When the account is exhausted.**

| Situation | Behaviour |
|---|---|
| Buckets cannot cover the head request | The caller waits on its ticket. The Harness repeats the reserve call (long-poll, 20 s each) until admitted or `max_wait` passes. While waiting, no Budget is reserved, and the Run's wall-clock Budget is paused for at most `max_wait`; the wait is recorded as `ao.limiter.wait_ms` |
| Wait exceeds `max_wait` for the class | `limiter_timeout`. No attempt exists, so nothing is charged. *Run turn:* the Run is suspended with `provider_busy` and its Work item is re-queued with backoff (60 s, doubling to 15 minutes), not counted as a crash or a failure; after 5 deferrals the Run stops with stop reason `rate_limited` and an `alert` Outcome. *Background job:* stays pending. *Recall embedding:* recall continues keyword-only and the briefing flags the semantic channel as degraded |
| Provider 429 despite admission (other consumers of the account, ramp limits, estimation error) | The attempt is `released`. The account and model class enter a cool-down of `max(retry-after, 1 s)` for all agents, and the effective rate factor falls multiplicatively (to 0.7 of its value, floor 0.25) and recovers by 0.05 a minute to 1.0. In-flight calls are not cancelled |
| Provider rate-limit headers show less remaining than the local buckets | The local buckets are lowered to the reported values (the headers describe the whole organisation); they are never raised from headers |
| Spend-cap 429 (`enforced_spend_limit_reached`, no `retry-after`) | The account is `closed` for all agents: admissions are refused with `account_spend_cap`, one probe attempt is allowed every 15 minutes, a critical alert fires, and Runs defer as for `limiter_timeout`. Retrying, including SDK retries, fails until access resumes, so none is attempted |
| Agent above its share while others are backlogged | Queued behind the others in finish-tag order; no penalty, no rejection |
| Agent above its share and nobody else is backlogged | Admitted (work-conserving) |
| Limiter queue longer than expected | `ao_limiter_queue_depth`, `ao_limiter_wait_seconds` and `AoLimiterWaitHigh` (§6.4) show it; intake is not throttled by the limiter, so queue age (`AoQueueAgeHigh`) is the symptom operators see |

**1.15.6 Interaction with the Budget.** The limiter spends no money and the Budget limits no rate. A reservation can pass one and fail the other; a refusal by either returns what the other took. A retry after an unknown outcome passes the limiter again (it is a new attempt).

**1.15.7 Restart and failure.** The limiter state is not persisted. After a data-service start the account runs at 50% of its configured rates for 60 seconds, because calls that were in flight before the restart are unknown. If the data service is down no call is possible anyway (no reservation), so the limiter adds no failure domain. It requires exactly one data-service instance (R-G10).

**1.15.8 Provider-side backstop.** The limiter is cooperative, and the Harness is not trusted. `ao deploy` therefore asks for one provider workspace per agent (already needed for reconciliation, §1.8) and, when an Admin key is supplied, sets each workspace's rate limits to its weighted share times 1.5 (some overcommit), using the provider's Rate Limits API for workspaces ([rate limits](https://platform.claude.com/docs/en/api/rate-limits)). A compromised or buggy Harness that ignores the limiter can then exhaust only its own workspace's limit, not the account. Without an Admin key this is documented as a manual step.

**1.15.9 Sizing check.** `ao deploy --plan` computes the mean demand (agents x calls a day / 86,400, as requests a minute) and, from the configured per-call averages, the token demand, and warns when any configured dimension is below three times the mean (the peak factor is an assumption). It also prints the callers-in-flight bound and the worst-case queue wait for the configured weights.

**1.15.10 Metrics.** `ao_limiter_wait_seconds`, `ao_limiter_queue_depth`, `ao_limiter_utilisation_ratio`, `ao_limiter_effective_rate_ratio`, `ao_limiter_denied_total`, `ao_limiter_provider_429_total`, `ao_limiter_agent_share_ratio` (§6.3). `/status` per agent shows its queue position and recent wait.

## 2. Migrations and upgrades

Under Topology A (§2.11) one data service migrates a database per agent. Replica rollouts are out of scope; compatibility in both directions, online DDL, interrupted-step repair, per-database failure isolation and a drained Harness shutdown remain.

### 2.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| CX-15 | Compatibility in both directions (old binary tolerates the expanded schema) | §2.3 |
| CX-15 | Contract only when incompatible consumers are gone, backfills are finished, and the rollback version no longer needs the removed structures | §2.4 |
| CX-15 | Resuming inspects and repairs catalog state (invalid indexes), not just reruns | §2.5 |
| CX-15 | The rollout sequence is a test requirement until executed | §2.10 |
| CX-15 | Online DDL as separate resumable steps, per partition; rollback by redeploy | §2.4, §2.5 |
| CX-15 | Application migrations have a deployment owner and privilege model | §2.8 |
| FB-13 | Lease-expiry suspension for downtime, now replaced by incarnation ownership; outage window, not counted as a crash | §2.6 |
| FB-13 | SIGTERM: stop claiming, let in-flight tools commit, release at a turn boundary | §2.7 |
| FB-13 | Concurrent index builds per partition | §2.5 |
| FB-13 | A per-agent client-version metric supports the deprecation window | §2.4 |
| FB-13 | Where the key that encrypts the JWT signing keys lives | §2.6 (no key at rest) |
| CX-18, FB-20 | pgmq upgrade procedure, version in the schema check | Moot: pgmq is dropped (ADR-0015). The same discipline applies to pgvector, §2.9 |
| FB-21 | Index DDL only in the operator-run job; the service role has no DDL | §2.5 |

### 2.2 Components and roles

| Component | Role | Rights |
|---|---|---|
| `ao-data migrate` (one-shot job) | `agent_<A>_owner`, one connection per agent database, direct (data-platform.md §1.4) | DDL, one database at a time. Run by `ao deploy` over every registered agent database in turn (§2.11), never by the serving process |
| `data-service` (one for the platform) | `agent_<A>` per database | Data rights only; no DDL and no `CREATE` (FB-21). One connection pool per agent database, through PgBouncer |

In compose, the migration job is a service with `depends_on: { postgres: { condition: service_healthy } }`, and the data service depends on it with `condition: service_completed_successfully` (both in the [Compose specification](https://github.com/compose-spec/compose-spec/blob/main/spec.md)). PgBouncer sits between the data service and Postgres. Session-level advisory locks, `LISTEN` and session `SET` do not work behind a transaction-mode PgBouncer ([features](https://www.pgbouncer.org/features.html)), so the migration job (which takes a session advisory lock) uses a **direct** connection to Postgres, the request path uses PgBouncer (R-G7), and the data service uses no `LISTEN` at all: its stream endpoints poll (data-platform.md §1.5, T2).

### 2.3 Migration files, phases and the compatibility check

TD-4's forward-only runner stays. Each file declares its phase in a header the runner parses and stores:

```sql
-- ao:phase: expand            -- expand | online | contract
-- ao:transactional: true      -- false when statements cannot run in a transaction block (CONCURRENTLY)
-- ao:requires-service: >=1.4.0   -- services at or above this version need this migration applied
-- ao:breaks-service: <1.4.0      -- contract only: services in this range cannot run after it
-- ao:gates: backfill=sessions_idx_v2; rollback_floor>=1.4.0; clients_api_level>=3   -- contract only
```

`schema_migrations(id, checksum, phase, requires_service, breaks_service, applied_at, runner_version)` records them. A checksum mismatch still refuses an edited file (TD-4).

| Phase | Allowed content | Runs |
|---|---|---|
| `expand` | Additive and backwards-compatible: new tables, nullable columns, columns with constant defaults, new indexes on empty tables, `NOT VALID` constraints, new functions. Never a rename, drop, type change, or `NOT NULL` on existing data | Before the new service version, while the old one serves |
| `online` | Long-running, non-blocking steps that only affect performance or enforcement: `CREATE INDEX CONCURRENTLY`, backfills, `VALIDATE CONSTRAINT`, `DETACH PARTITION … CONCURRENTLY` | As recorded resumable steps (§2.5), any time after the expand |
| `contract` | Drops, renames, `NOT NULL`, validated constraints that the old version would violate | Only after the gates in §2.4 hold |

**Locking facts the phases rely on** (PostgreSQL 18 documentation):

- `ADD COLUMN` with a non-volatile default does not rewrite the table; a volatile default, a stored generated column or an identity column rewrites it ([ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)).
- `ADD CONSTRAINT … NOT VALID` skips the scan; `VALIDATE CONSTRAINT` takes only `SHARE UPDATE EXCLUSIVE`. `SET NOT NULL` scans the table unless a valid `CHECK` constraint already proves no NULLs, so the safe route is `CHECK … NOT VALID`, validate, then `SET NOT NULL` ([ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)).
- `CREATE INDEX CONCURRENTLY` cannot run in a transaction block ([CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html)), which is why `ao:transactional: false` exists and why the runner executes such files one statement at a time.
- Every DDL step sets `lock_timeout` (default 5 s) so a statement waiting for a lock fails fast instead of queueing behind a long transaction and blocking everyone behind it ([lock_timeout](https://www.postgresql.org/docs/18/runtime-config-client.html)); the step is retried with backoff.

**Startup check (replaces "refuse newer or older").** A data service of version `V` reads `schema_migrations` (rows, not files) and starts only if all hold:

1. every migration whose `requires-service` range contains `V` is applied (the schema it needs exists);
2. no applied migration has a `breaks-service` range containing `V`;
3. every applied migration it does not know is `expand` or `online` (declared compatible with all earlier versions); an unknown `contract` migration refuses the start.

This is the "both directions" rule: an N-1 binary starts on a schema expanded by N (rule 3), and an N binary refuses a schema that lacks its expand step (rule 1). Version `V` also compares the pgvector extension version in `pg_extension` against the range it declares (§2.9).

**API compatibility.** The `/v1` contract is additive within a major version. Responses may gain fields; clients ignore unknown response fields; the service ignores unknown request fields that are marked optional in its schema. `GET /v1/meta` returns `{service_version, api_level, min_client_api_level}`. A new Harness feature-gates a field behind the service's `api_level`, so a new Harness works against an N-1 service during a rollback. Removing or changing a field needs a deprecation window announced with the `Deprecation` ([RFC 9745](https://www.rfc-editor.org/rfc/rfc9745.html)) and `Sunset` ([RFC 8594](https://www.rfc-editor.org/rfc/rfc8594.html)) headers and a major version.

**Supported combinations:** data service in {N, N-1} with Harness in {N, N-1}, and the `ao` CLI within one minor version. Anything else is refused at registration with a clear error.

### 2.4 Contract gates, client versions, rollback

A `contract` migration refuses to run unless all gates in its header hold. The runner evaluates them and prints each result.

| Gate | Source | Meaning |
|---|---|---|
| `backfill=<step>` | `schema_steps` row `done` | The data the removal depends on has been moved |
| `rollback_floor>=X` | `deploy_state.rollback_floor`, set by `ao deploy --finalize` | The operator declared that version X is final: no rollback to a version that needs the structure being removed |
| `clients_api_level>=n` | `client_versions` table | No client below `api_level n` has made a request within the deprecation window (default 14 days) |
| `backup_age<=T` | backup status interface (data-platform.md §5.3) | A recent backup exists, because after a contract the only way back is a restore |

**Client versions.** Every request carries `AO-Client: <kind>/<version> api=<level>` (kind: `harness`, `ao-cli`, `orchestrator`, `channel`). The data service maintains `client_versions(kind, version, api_level, first_seen, last_seen, request_count)` and exports `ao_client_last_seen_age_seconds{kind,version,support}`, where `support` is `current`, `deprecated` or `unsupported`, computed by the service from the client's `api_level` against its own. This also covers the orchestrator, which is a client of the HTTP surface even in a one-Harness deployment.

**Rollback rules.**

- *Before finalize:* roll back by redeploying the previous images (Harness first, then service, the reverse of the upgrade). The schema stays expanded, and the old binaries run on it (rule 3).
- *After a contract:* the previous version cannot run (its `breaks-service` range refuses it). The only way back is a restore. The runner prints and records this at the moment it runs a contract, and refuses without a fresh backup.

This is the "previous version recoverable" of R16: by redeploy until finalize, by restore afterwards.

### 2.5 Online DDL: steps, per-partition builds, interrupted-step repair

`schema_steps(step_id, migration_id, partition text null, statement_sha256, status, attempt, started_at, finished_at, backend_pid, last_error)` with `status` in `pending, running, done, failed`. The runner executes pending steps one at a time, each in autocommit, with `application_name = 'ao-migrate:<step_id>'`, `lock_timeout` set, and a `statement_timeout` of 0 for builds. A step is idempotent by design: each starts by inspecting the catalog.

**Per-partition index builds.** PostgreSQL does not support `CONCURRENTLY` on a partitioned table's index, and documents the workaround ([partitioning](https://www.postgresql.org/docs/18/ddl-partitioning.html), [CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html)). Session-entry partitions are monthly, so a new index is built as:

1. `CREATE INDEX name ON ONLY parent (…)`: creates an invalid parent index, metadata only;
2. for each partition, one step: `CREATE INDEX CONCURRENTLY name_p ON partition (…)`;
3. `ALTER INDEX name ATTACH PARTITION name_p` per partition. When the last one attaches, the parent index becomes valid.

New partitions created later with `CREATE TABLE … PARTITION OF` get a matching index automatically. Only one concurrent build can run on a table at a time, so steps for one table are serial. Builds of embedding HNSW indexes use `maintenance_work_mem` and parallel workers ([pgvector](https://github.com/pgvector/pgvector#index-build-time)); the runner sets them per session from `ao deploy` settings and a cluster-wide slot (R-G4). Build duration at 1M vectors is `[UNVERIFIED]` until the load test measures it.

**Catalog inspection and repair before every resume.** Re-running the statement is not enough: a failed concurrent build leaves an invalid index that still costs write overhead and is ignored by queries ([CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html)). On resume the runner checks:

| Catalog check | Finding | Repair |
|---|---|---|
| `pg_index.indisvalid = false` (also `indisready`) for the step's index name or its `_ccnew`/`_ccold` variants ([pg_index](https://www.postgresql.org/docs/18/catalog-pg-index.html)) | An earlier build failed or was killed | `_ccnew`: `DROP INDEX CONCURRENTLY`, then rebuild. `_ccold`: drop it, since the rebuild succeeded. Plain invalid: `REINDEX INDEX CONCURRENTLY` or drop and rebuild ([REINDEX](https://www.postgresql.org/docs/18/sql-reindex.html)) |
| `pg_stat_activity` has a backend with `application_name = 'ao-migrate:<step_id>'`, or `pg_stat_progress_create_index` shows the index ([progress reporting](https://www.postgresql.org/docs/18/progress-reporting.html)) | A previous runner's backend is still working | Wait for it. If its runner is gone and `backend_pid` is stale, terminate it with `pg_terminate_backend`, then repair as above |
| `pg_inherits.inhdetachpending = true` ([pg_inherits](https://www.postgresql.org/docs/18/catalog-pg-inherits.html)) | `DETACH PARTITION … CONCURRENTLY` was interrupted | `ALTER TABLE … DETACH PARTITION … FINALIZE`; at most one partition can be pending ([ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)) |
| `pg_constraint.convalidated = false` ([pg_constraint](https://www.postgresql.org/docs/18/catalog-pg-constraint.html)) | A `NOT VALID` constraint awaits validation | `VALIDATE CONSTRAINT` (the next step) |
| An expected object is missing | The step had not completed | Run the step |

The runner records what it found and what it did in `schema_steps.last_error` and the audit log. Concurrent migration runners are excluded by the advisory lock.

**Partitions ahead.** `session_entries` has no default partition: `DETACH PARTITION … CONCURRENTLY` is not allowed on a table with a default partition ([ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)), and ADR-0015's archival depends on detaching. A maintenance job pre-creates the next two months' partitions (create the table with a `CHECK` equal to the bound, attach it, drop the redundant check, as the [partitioning docs](https://www.postgresql.org/docs/18/ddl-partitioning.html) recommend, to avoid a long scan under `ACCESS EXCLUSIVE`). `ao_session_partitions_ahead_months < 1` alerts; an insert with no partition fails loudly and the Run stops with `error`.

### 2.6 Planned outage window and the incarnation model

A data-service restart during an upgrade is seconds long. The Harness treats any data-service unavailability (connect error, timeout, 5xx, or `503 maintenance` from a draining service) as a bounded **outage pause**:

| Phase | Duration | Harness behaviour |
|---|---|---|
| `paused` | Up to `outage_window` (default 15 minutes) | No new claims, no new model attempts (none can be reserved), no new tool calls. Tool calls already running finish. Their journal completions and settlements are held in memory and retried with their original idempotency keys. The Run's wall-clock Budget is paused. Readiness reports `degraded` |
| `abandoned` | After the window | Runs stop with stop reason `data_unavailable`; remaining tool subprocesses are killed (process group), so their calls become `unknown` at recovery. The Harness stays up and registered and retries registration with backoff; it does not exit |
| `resumed` | When the service returns | The Harness re-exchanges its credential (tokens do not survive a data-service restart, below), checks that its incarnation is still current, posts held completions, and resumes through the normal recovery path |

- **Not a crash.** An outage never increments a Work item's crash count. Only an incarnation that ends uncleanly does (counting rules belong to the recovery spec, FB2-14).
- **Nothing expires during the outage.** There is no lease, so the FB-13 condition "the data service suspends lease expiry for a grace period after its own downtime" is not needed. That mechanism existed only to protect the 5-minute lease from the outage window; under FB2-13's incarnation ownership the lease no longer exists.
- **Window arithmetic.** Expand migrations and the data-service swap fit in seconds. Any `contract` step that needs `ACCESS EXCLUSIVE` must be estimated at less than `outage_window - 5 minutes`; otherwise it has to be rewritten as `online` steps. `ao deploy --plan` prints the estimate and refuses when it exceeds the budget.
- **JWT signing keys.** The platform has one data service process (Topology A), so it holds its signing key **in memory only**, generated at start. There is no key at rest, hence no key-encrypting key. A restart invalidates outstanding access tokens and every Harness re-exchanges its credential, with a random delay of 0 to 10 seconds so twenty agents do not arrive at once. If replicas of the data service are ever introduced, signing keys must be shared: stored in the platform database encrypted with a key supplied as a Docker secret (`ao_signing_kek`), not in the same volume or image. That is the answer to the FB-13 question, stated now so replicas cannot be added by accident (R-G10).

### 2.7 Harness SIGTERM drain

Docker sends `SIGTERM` and, after the grace period, `SIGKILL`; the Compose default `stop_grace_period` is 10 seconds ([stop](https://docs.docker.com/reference/cli/docker/container/stop/), [Compose spec](https://github.com/compose-spec/compose-spec/blob/main/spec.md)). A Harness with 30-minute Runs cannot drain in 10 seconds, so the generated Compose file sets `stop_grace_period: drain_timeout + 20s` and `ao deploy` validates that relationship.

On `SIGTERM` (handled by the asyncio loop):

1. **Stop admitting.** `/ready` returns 503. No new Work item is claimed and no new Run starts. Maintenance workers finish their current job or abandon it at the deadline. Trigger intake is not in the Harness (it has no inbound port, data-platform.md §3.3): the gateway and the data service keep accepting, since that queue is durable.
2. **Reach turn boundaries.** Each Run finishes its in-flight model stream (its attempt settles normally) and its in-flight tool calls, up to `drain_timeout` (default 120 s). Tool calls get no new work after the boundary. Parked Runs need nothing.
3. **Commit.** Journal completions, Session entries and settlements are written. A Run that reached a boundary is recorded as `suspended_clean`.
4. **Deadline.** Tool calls still running at `drain_timeout` receive `SIGTERM` to their process group through the runner, then `SIGKILL` after 5 seconds. A killed call with an external or destructive Effect class is journaled `interrupted` and handled as `unknown` (ADR-0007). A killed `read` or `workspace` call is journaled as cancelled. Model streams still open are cancelled; their attempts become `settled_estimated`.
5. **Telemetry.** `force_flush` with a 5-second bound.
6. **Retire.** `POST /v1/incarnations/{id}/retire` with the `suspended_clean` Runs. Their claims become immediately resumable by the next incarnation without a crash count and without `unknown` markers, except for calls killed at the deadline.
7. Exit 0. A second `SIGTERM` or `SIGINT` skips straight to step 4 with a zero deadline.

This replaces "release the lease at a turn boundary" from FB-13, since there is no lease.

**Data service on `SIGTERM`:** readiness 503; in-flight requests complete (up to 30 s); long-poll streams return 204 so clients repoll; the pool closes; `stop_grace_period` 45 s.

### 2.8 Application migrations

There are none. Server-side Application plugins are dropped (FB2-21), so there is no `app_<name>` schema, no `app_<name>_owner` role and no `agent/migrations/`. An Application keeps structured data in the per-agent document store ([data-platform.md §7](data-platform.md#7-application-document-store)); the indexes it declares in `agent.yaml` are created by the engine's migration job, so every migration in §2 is an engine migration, and the data service never executes Application code.

### 2.9 Extensions and the Postgres version

- **pgmq is gone** (ADR-0012 as amended), so CX-18's and FB-20's installer-ordering and version-check conditions are moot. The same discipline applies to pgvector: `ALTER EXTENSION vector UPDATE` is run **per database** after the extension binary on the server is upgraded ([pgvector upgrading](https://github.com/pgvector/pgvector#upgrading)). It is an `expand`-phase step recorded in `schema_migrations`; the startup check compares `pg_extension.extversion` with the range the service declares.
- **Behaviour changes in extension upgrades.** pgvector 1.0 enables iterative HNSW scans by default and documents a possible regression for queries with a distance filter ([upgrade notes](https://github.com/pgvector/pgvector#upgrade-notes)). The data service therefore sets `hnsw.iterative_scan` explicitly per transaction (`SET LOCAL`) instead of relying on defaults, so an extension upgrade cannot change retrieval behaviour silently.
- **Major Postgres upgrades** (`pg_upgrade` or dump/restore plus reindex) are not migrations and are not done by the runner. Under Topology A there is one server for every agent, so extension and major upgrades are platform events that involve all agents at once; the procedure belongs to `data-platform.md` (R-G8). PostgreSQL 19 was released on 2026-11-19 (banner on the PostgreSQL documentation site); the statements in this document were verified against the 18 documentation and are `[UNVERIFIED]` for 19. pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG and pgmq is gone, so TD-2's reason for pinning 18 no longer exists: the major version is chosen on its own merits.

### 2.10 Rollout test requirement (until executed, this is the acceptance test)

The roadmap's "upgrade tests in both directions" (M7) means this sequence, run in CI against real Postgres and the real images:

1. Apply version N's expand migrations while N-1 data service and Harness run under the conformance suite and a synthetic load. Nothing fails.
2. Start N data service with the N-1 Harness; then N Harness.
3. Roll back: N-1 Harness, then N-1 data service, on the expanded schema. Nothing fails.
4. Kill `-9` the runner during `CREATE INDEX CONCURRENTLY` on one partition; resume; verify the invalid index was repaired and exactly one valid index exists.
5. Interrupt `DETACH PARTITION … CONCURRENTLY`; resume; verify `FINALIZE`.
6. Run the contract after the gates; verify N-1 refuses to start and N runs; verify the runner refuses the contract when a gate is unmet.
7. `SIGTERM` a Harness with an in-flight tool call and an in-flight model stream: no `unknown` journal entries when the call finishes inside `drain_timeout`; one `settled_estimated` attempt when the stream is cancelled at the deadline.
8. Restart the data service during a Run: the Run pauses and resumes, with no crash count and no `unknown`.
9. Restart the Postgres container: the service reconnects; the Harness stays within the outage window.
10. With at least three agent databases, one deliberately left incompatible with the new data-service version: the data service starts, serves the other agents, and answers 503 `schema_incompatible` for the one.
11. Swap the platform data service with twenty Harnesses connected: all pause and resume within the outage window, and the burst of credential exchanges succeeds.
12. Run the conformance suite through PgBouncer in transaction mode: no session-level feature is in use on the request path.

### 2.11 One data service, many databases (Topology A)

- **The migration unit is a database.** `ao-data migrate --all` visits the registered agent databases serially (and takes a cluster build slot for heavy steps, R-G4). Each database has its own `schema_migrations`, `schema_steps` and advisory lock. A failure in one database does not stop the others; `ao deploy --plan` reports per database.
- **Rollout.** (1) Expand every database. (2) Run `ao-data migrate --check --all`: the startup check of the new data-service version against every database, as a dry run. (3) Refuse the swap unless all pass; `--exclude <agent>` swaps anyway and leaves that agent unavailable until fixed. (4) Swap the single data service: one brief outage for all agents (§2.6). (5) Upgrade Harnesses agent by agent inside the N/N-1 window.
- **Per-database startup check.** A database that fails the check (§2.3) is marked `schema_incompatible`: requests for that agent get 503, other agents are served, and `ao_agent_database_state` and an alert show it. The service itself starts.
- **Contract gates are per database.** `clients_api_level` is evaluated from that agent's `client_versions`. `rollback_floor` for the data-service version is platform-wide, because there is one binary; the Harness side is per agent.
- **PgBouncer in the data path.** The request path uses transaction pooling; session-level features (`LISTEN`, session advisory locks, `WITH HOLD` cursors, `PREPARE`) are not used there ([features](https://www.pgbouncer.org/features.html)). `SET LOCAL` inside a transaction is used for `hnsw.iterative_scan` (§2.9) `[UNVERIFIED against PgBouncer; covered by the conformance test of item 12]`. Prepared statements need either `max_prepared_statements` above zero in PgBouncer ([config](https://www.pgbouncer.org/config.html)) or none in the driver; `data-platform.md` chooses.
- **One build at a time.** Online index builds across all agent databases are serialised by a cluster-wide slot (R-G4); PostgreSQL itself only serialises concurrent builds per table.

## 3. TLS and identity operations in Compose

Compose is the only deployment on the roadmap. Maintainer decision 8 requires TLS on every connection; decision 7 requires a per-agent Docker secret exchanged for short-lived tokens, each recording its issuing secret. FB2-26 notes that nothing yet issues, distributes or rotates the certificates.

### 3.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| FB2-26 | A local CA issued by `ao deploy`; issuance, distribution, rotation; an expiry metric and alert | §3.2 to §3.5 |
| CX-19 | Each access token is bound to its issuing credential ID or revocation generation, checked per request | §3.6 |
| CX-19 | Immediate revocation; rotation with overlap; rate limits; audited issuance; incident procedure | §3.6, §3.8 |
| CX-19 | "Dev and compose" is an explicit support policy, not a claim that compose cannot be production | §3.9 |
| FB-14 | TLS on the runtime-to-data-service hop; the data service mints the identity; compose has no production identity unless stated | §3.2, §3.6, §3.9 |

Topology A fixes the shape: **one data service for the platform**, one Postgres server with a database per agent, and PgBouncer between them. There is one server certificate for the data service, one for PgBouncer, one for Postgres, one for the gateway's internal hop and one for the broker, not one per agent; every agent still has its own credential (§3.6). Because the service must resolve a credential to an agent before it can choose a database, the credential registry lives in the platform's `ao_control` database ([data-platform.md §4.2](data-platform.md#42-principals-and-credentials)).

**One accepted exception to "TLS on every connection" (maintainer decision).** The `CONNECT host:443` request line on the broker's tunnel listener is cleartext on the isolated per-agent network when a client cannot speak TLS to a proxy. What follows inside the tunnel is the client's own TLS to the destination, the request line names a host and never a credential, and the network contains one agent's Harness or slot and the broker. Every other connection verifies a certificate from the deployment CA (§3.2). Detail and limits: [trust-and-egress.md §5.2](trust-and-egress.md#52-network-design).

### 3.2 The deployment PKI

`ao deploy` creates and owns the PKI on the operator's machine, under `pki/` (mode 0700, git-ignored, part of the operator secret inventory, §3.7). The CA private key **never** enters a container.

| Item | Design |
|---|---|
| CA | One self-signed CA per deployment, ECDSA P-256, validity 5 years, `basicConstraints CA:TRUE, pathlen:0`, `keyUsage keyCertSign, cRLSign`. **Name constraints** limit it to the deployment's names, so a stolen CA key cannot impersonate arbitrary hosts to anything that trusts it ([RFC 5280 §4.2.1.10](https://www.rfc-editor.org/rfc/rfc5280#section-4.2.1.10), [OpenSSL extension docs](https://docs.openssl.org/master/man5/x509v3_config/), [cryptography `NameConstraints`](https://cryptography.io/en/latest/x509/reference/)). Enforcement by Python's `ssl` follows from OpenSSL's verification `[UNVERIFIED in the sandbox spike]` |
| Names | Compose network aliases under `ao.internal`: `data.ao.internal` (data service, including the viewer), `gateway.ao.internal` (the gateway's internal hop), `broker.ao.internal`, `pgbouncer.ao.internal` and `postgres.ao.internal`. `.internal` is reserved by ICANN for private use ([resolution, 2024-07-29](https://www.icann.org/en/board-activities-and-meetings/materials/approved-resolutions-special-meeting-of-the-icann-board-29-07-2024-en)). The CA's permitted DNS subtree is `ao.internal` |
| Leaf certificates | `serverAuth` only; SAN is the alias; ECDSA P-256; validity 90 days; `notBefore` backdated one hour for clock skew. No client certificates: identity is the credential of §3.6 (mTLS is a later identity provider) |
| Library | The `cryptography` package (`CertificateBuilder`, `NameConstraints`) in the `ao` CLI; no `openssl` binary needed |
| Out of scope | The ingress gateway's public hostnames. It terminates TLS with the operator's real certificate; the local CA is for deployment-internal hops only ([data-platform.md §3.2](data-platform.md#32-the-ingress-gateway)) |
| Trust scope | The CA certificate is given **explicitly** to the sockets that need it (`ssl.create_default_context(cafile=…)`, `sslrootcert=`). It is never added to a container's system trust store, so it cannot validate provider, MCP or OTLP endpoints |

**Connections and settings.**

- *Harness to data service:* HTTPS; `CERT_REQUIRED` with hostname checking; the CA bundle at `/run/secrets/ao_ca`. There is no plaintext option (decision 8). In-process tests use a throwaway CA fixture.
- *Data service to PgBouncer to Postgres:* both hops verify the server certificate. The data service connects to PgBouncer with `sslmode=verify-full` and `sslrootcert`; PgBouncer accepts only TLS (`client_tls_sslmode=require`, with its own key and certificate) and connects to Postgres with `server_tls_sslmode=verify-full` and a CA file. PgBouncer's client TLS is disabled by default and its server mode defaults to `prefer` ([config](https://www.pgbouncer.org/config.html)), so both must be set explicitly. libpq verifies the host name only in `verify-full` ([libpq SSL](https://www.postgresql.org/docs/18/libpq-ssl.html)). `pg_hba.conf` accepts only `hostssl … scram-sha-256` and rejects `hostnossl`. The direct connection (migrations) use the same settings against Postgres.
- *Harness to OTLP collector and to MCP servers:* an operator-configured endpoint and CA, explicitly (§6.5).

### 3.3 Distribution in Compose

Certificates and keys reach containers as Compose secrets with `file:` sources, mounted at `/run/secrets/<name>` ([Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)). Two facts shape the procedure, both from the Compose specification:

- A secret's `uid`, `gid` and `mode` are **not implemented** for file sources, because the bind mount does not allow uid remapping; the default mode is world-readable (0444) ([spec](https://github.com/compose-spec/compose-spec/blob/main/spec.md)). The permissions inside the container are the permissions of the host file.
- Compose bind-mounts a single file per secret. `[UNVERIFIED]` whether a replaced host file (new inode) is seen by a running container; therefore **rotation never relies on live replacement** (§3.4).

So `ao deploy`:

1. writes each secret file on the host with mode 0400 and the owner set to the service's uid (it knows the uid from the image build argument) where it has the rights; otherwise it reports that the file is readable by any process in the container;
2. verifies after `up` that each service can read its own files and cannot read others' (`docker compose exec` check as the service uid);
3. places private keys only in the container that needs them: the data service's key in `data-service`, the gateway's, the broker's and Postgres's keys in their own containers, the CA certificate (never its key) in every container that verifies a peer;
4. keeps the tool runner and any untrusted code out of every container that holds a secret. The Harness container runs trusted Extension code and holds only its own runtime secret and provider keys; the tool runner has no secrets (decision 6), and effect credentials are in the broker only (§3.7).

### 3.4 Rotation procedures

| What | Procedure | Interruption |
|---|---|---|
| Leaf certificate | `ao pki renew` (run by `ao deploy` when a leaf has under 30 days left, or by cron, a systemd timer or the orchestrator). Issues new leaf and key; writes files; recreates only the affected container with `docker compose up -d --force-recreate <service>` | Data service: seconds, absorbed by the outage pause (§2.6). Postgres: see below |
| Postgres leaf | Postgres reads its SSL files at start and on configuration reload ([SSL setup](https://www.postgresql.org/docs/18/ssl-tcp.html)). Write the new files **in place** (same inode), then `SELECT pg_reload_conf()`, then probe (§3.5). If the probe still shows the old certificate, recreate the container. A reload with a broken file keeps the old settings, so a bad renewal does not cause an outage | None if the reload works |
| CA | `ao pki rotate-ca`: (1) generate CA2; (2) distribute the bundle CA1+CA2 to every trust store (recreate consumers); (3) issue all leaves under CA2 and deploy them; (4) after a grace period (default 14 days) and a probe showing every observed chain ends in CA2, remove CA1 from the bundle. Each step is idempotent and recorded in `pki/state.json` | Brief per container recreate |
| CA key lost | Same as rotation but without overlap: a short outage. This is why the operator secret inventory lists `pki/` for backup | Outage |
| Data-service signing key | None; in memory (§2.6) | One re-exchange |

Python's TLS context can be reloaded in a running server only if the HTTP server is built to do it `[UNVERIFIED]`; the data service does not rely on it and uses a recreate.

### 3.5 Expiry visibility

Expiry in compose is a silent outage unless something watches it. Every process exports:

| Metric | Meaning |
|---|---|
| `ao_tls_certificate_not_after_timestamp_seconds{role,subject}` | `role` is `server` (own leaf), `trust_anchor` (each CA in its bundle) or `peer` (the certificate observed in the last successful handshake with a peer) |
| `ao_tls_served_matches_disk{subject}` | 1 if the certificate the process serves equals the file on disk; 0 means a renewal was written but the process still serves the old one |

The data service also probes the PgBouncer and Postgres server certificates at start and hourly: it sends the protocol `SSLRequest` message to Postgres (code 80877103, [message formats](https://www.postgresql.org/docs/18/protocol-message-formats.html)) or opens a TLS connection to PgBouncer, upgrades the socket with the deployment CA and reads the peer certificate's `notAfter` ([`ssl.cert_time_to_seconds`](https://docs.python.org/3/library/ssl.html) or `cryptography`'s `not_valid_after_utc`). `ao deploy status` prints the same values.

Alerts (§6.4): leaf under 21 days is a warning, under 7 days critical, expired critical; a CA under 180 days warning and under 60 days critical; `served_matches_disk == 0` for 10 minutes. Leaf validity of 90 days with renewal at 30 days leaves a 9-day gap between the renewal trigger and the warning, so a warning means renewal failed.

### 3.6 Per-agent credentials: tokens, revocation, audit

```sql
agent_credentials(
  credential_id uuid primary key, agent_id text, kind text,        -- 'runtime' | 'operator' | 'service' | 'relay' | 'internal'; platform table in ao_control (data-platform.md §4.2)
  secret_sha256 bytea,                                              -- 256-bit random secret; SHA-256 is enough
  state text,                                                       -- pending | active | retiring | revoked
  generation int, created_at, activate_at, not_after null, revoked_at null, revoked_by null, reason null);

auth_events(id, at, credential_id null, incarnation_id null, source text, result text,
            -- issued | denied_unknown | denied_revoked | denied_expired | rate_limited
            token_jti null, token_exp null, prev_hash, hash);       -- chained into the audit log
```

- **Generation.** `ao deploy` creates the secret with 256 random bits and stores only its SHA-256. A secret with this entropy needs no slow hash.
- **Token.** `POST /v1/auth/token` presents the secret. The 15-minute JWT (TD-8) carries `sub` (agent or principal), `kind`, `cid` (credential id), `gen` (generation), `rg` (revocation generation), `inc` (incarnation id, runtime tokens only), `jti`, `aud=ao-data`. It carries identity only; grants are evaluated per request.
- **Bound to the credential, checked per request.** Every request verifies signature and expiry, then looks up `cid` in the in-memory credential table and requires state `active` or `retiring` and an unchanged `gen` and `rg`. The table is the single process's own cache of `agent_credentials` and is updated synchronously by the same operations that change a credential, so revocation takes effect on the next request, with no cache delay. (If replicas ever exist, the table is refreshed by polling, `revocation_poll` 2 s, and token exchange and operator calls read the row; `LISTEN/NOTIFY` is not used, data-platform.md T2 and §4.3.) This is the property the CX-19 condition names, and it holds for the Kubernetes provider later: the token binds to the workload identity's revocation generation.
- **Revocation.** `ao secret revoke <credential_id> --reason …` (operator API): state becomes `revoked` in the same transaction as the audit row, and **before it returns, the event is written to the security ledger outside the database** (§7, R-B5), so a restore cannot resurrect the credential. All its tokens fail on their next request with 401 `credential_revoked`. A Harness holding a revoked credential cannot continue; revoke it only after the replacement is distributed, except under compromise.
- **Rotation with overlap.** `ao secret rotate`: create credential B as `pending`; `ao deploy` delivers it (recreating the Harness container with the new secret file); on B's first successful exchange B becomes `active` and A becomes `retiring` with `not_after = now + overlap` (default 24 hours); A turns `revoked` when `not_after` passes (evaluated at request time, so no timer). Both are accepted during the overlap only.
- **Audit.** Every exchange, success or failure, is an `auth_events` row chained into the append-only audit log (requirements §4 asks for tamper evidence). Steady state is about 100 exchanges a day per agent.
- **Rate limits.** At most 10 failed exchanges per minute per source, and 60 successful exchanges per credential per hour; beyond that, `rate_limited` and `ao_auth_denied_total{reason}` alerts. A normal Harness exchanges about 4 times an hour.
- **Identity of the process.** The incarnation id is minted by the data service at registration (not self-declared), as §0.2 assumes.
- **Operator principals and service credentials** are separate kinds with different rules (§3.6a).

### 3.6a Operator principals and service credentials (maintainer decision 3; FB2-15)

Three kinds of caller reach the data service, and the kind decides what it may do.

| Kind | Represents | Obtains tokens by | May | Never |
|---|---|---|---|---|
| `runtime` (§3.6) | One Harness | Secret exchange | The agent API within its grants | Any operator capability |
| `operator` | One named person (a principal) | OIDC login against the operator's identity provider, or `ao operator login` with a per-person token (local mode). Tokens are short-lived: a browser session of at most 8 hours, API tokens of 15 minutes | The rights of its roles ([orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles)) | Be shared or be a group |
| `service` | One integration: the orchestrator, a polling connector, a gateway adapter registration | Secret exchange, as §3.6 (an adapter registration by the vendor's signature) | Only the closed list of [orchestration-and-operators.md §1.2](orchestration-and-operators.md#12-credential-kinds): `trigger.submit`, `blobs.upload`, `work.cancel_own`, `results.read:own` or `:agent`, `results.ack`, `artefacts.read` | **Approve, deny, answer, promote, declassify, redact, delete, register a callback, declare tools, administer secrets or Budgets, or use the viewer** |
| `relay` | A chat app that fronts people | Secret exchange | Assert an end user's identity; read request views; relay allow-once decisions and answers within its bound; submit chat Triggers | Act without a mapped identity; choose "always allow"; hold operator tokens |
| `internal` | `ingress-gateway`, `delivery-worker`, `broker` | Docker secret, internal audience | The internal API | Be issued to a person or a Harness |

```sql
operator_principals(principal_id uuid primary key, display_name text, idp_subject text null,
                    state text,            -- active | disabled
                    created_at timestamptz, created_by uuid);
principal_grants(principal_id uuid, role text,           -- viewer | controller | approver | auditor | admin | platform_admin | custom (orchestration §8.2)
                 agent_scope text[]);                    -- agent names, or '*'
service_credentials(credential_id uuid primary key references agent_credentials,
                    name text, rights text[], agent_scope text[], owner_principal_id uuid);
operator_events(id, at, principal_id null, credential_id null, auth_method text, session_id text null,
                action text, agent text null, target text null, result text,
                prev_hash, hash);                        -- chained into the audit log
```

`agent_credentials.kind` is `runtime`, `operator`, `service`, `relay` or `internal`. The credential registry, the principal tables and `operator_events` are platform-level tables in `ao_control` (data-platform.md §4.2, R-G11).

1. **Individuals only.** `ao operator add --name … --role …` creates one principal per person. Shared and group principals do not exist. Every approval, denial, promotion, redaction, deletion, tool declaration, secret operation, Budget boost and view records `principal_id`, `auth_method` and the session.
2. **Roles.** `viewer`: the viewer (§6.8) and status. `controller`, `approver`, `auditor`, `admin` and `platform_admin` carry the rights of orchestration-and-operators.md §8.2 (approve, decide "always allow", promote, tool declarations, secret and Budget administration, deletion, principal management). Each grant carries an `agent_scope`; a principal outside an agent's scope receives 404 for it.
3. **Service credentials can never approve.** This is enforced in code, not configuration. Human-only capabilities are issued only on `operator` tokens, plus the bounded relayed allow-once `approve` and `answer` of a `relay` that names a mapped person. Creating a service credential with a human-only right is rejected, and a request with a service or runtime token on a human-only route returns 403 `principal_required` and is audited. No administrator setting changes this.
4. **Relayed approvals.** A `relay` may carry an end user's identity and relay allow-once decisions and answers within its bound ([orchestration-and-operators.md §8, §9.3](orchestration-and-operators.md#9-human-requests-approval-and-question)); the approver recorded is the mapped person with the relay as `via`. "Always allow" is a direct operator call. A Channel or an orchestrator without a relay credential can only notify and link to the data service, where the person authenticates as themselves and the request is rendered from the stored Session entry.
5. **Lifecycle.** A principal is `active` or `disabled`. Disabling takes effect on the next request (the data service keeps the same in-memory table as §3.6) and ends its sessions. Offboarding is: disable, then review `operator_events`. Service credentials follow the §3.6 states, are created by an admin, and are rotated at least every 180 days.
6. **Audit.** Every principal action, denial included, is a chained `operator_events` row. Viewer reads are audited before they are served (§6.8).
7. **Orchestrator credentials.** One `service` credential per integration with the smallest scope; separate credentials for intake and for result retrieval, so a routing credential cannot do both. Content crossing agents keeps its ceiling and attestation ([orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents)).

### 3.7 Secret inventory (what `ao deploy` creates and who holds it)

| Secret | Created by | Held by | Where | Rotation | Revocation effect |
|---|---|---|---|---|---|
| Per-agent runtime credential | `ao deploy` | Harness | Docker secret `/run/secrets/ao_agent_secret` | At most 180 days; at once on suspicion | Harness cannot exchange; tokens die |
| Provider API key (one per agent, §1.8) | Operator | Harness | Docker secret or env | Per provider policy | Calls fail; Budget unaffected |
| Embedding provider key | Operator | Harness | As above | As above | Semantic channel off |
| Effect credentials: git, registry, Slack, other API and remote or stdio MCP credentials | Operator | `broker` only | Docker secrets mounted only in the broker container; records in `egress.yaml` ([trust-and-egress.md §2.3, §6.4](trust-and-egress.md#23-the-allowlist-format)) | Per provider policy | The effect fails; neither the Harness nor a runner ever held it |
| Broker listener leaf key | `ao deploy` | `broker` | Docker secret | 90 days | New leaf |
| Provenance key per agent (signs attestations) and its key-encrypting key | Data service | Data service (key encrypted in the control store; KEK a Docker secret) | `ao_control`; Docker secret | 90 days; old public keys verify for `attestation_key_grace` ([trust-and-egress.md §4.5](trust-and-egress.md#45-key-management-in-the-data-platform)) | New `kid`; attestations under a revoked key are refused |
| Callback signing secrets | `ao callbacks create` | `delivery-worker` | Docker secret | `ao callbacks rotate`, 24 h overlap | Deliveries fail 401 until the receiver is updated |
| Callback header credentials | Operator | `broker` | Records in `egress.yaml` | Per receiver | Delivery fails |
| Adapter signing secrets (webhook sources) | Operator | The platform (the gateway holds a verifier snapshot) | Docker secret | Per source | That source's Triggers are refused |
| Artefact-link HMAC key | `ao deploy` | `ingress-gateway` | Docker secret | Freely (links live 15 minutes) | Outstanding links stop verifying |
| Operator principal credentials | Identity provider, or `ao operator add` | Individual operators | Identity provider; in local mode a per-person token the operator keeps | Per identity-provider policy; local tokens 90 days | Principal disabled; sessions end |
| `service` and `relay` credentials | An administrator | The integration | Operator-held | At most 180 days | The integration loses access; a service credential could not approve in any case, and a relay only within its bound |
| Postgres owner and runtime passwords (per agent) | `ao deploy` | `ao-data migrate`, data service, PgBouncer's `userlist.txt` | Docker secrets; `scram-sha-256` | `ALTER ROLE … PASSWORD` plus recreate | Service or migration cannot connect |
| Ledger key `ao_ledger_key`, gateway signing key, ingress verifiers | See [data-platform.md §4.4](data-platform.md#44-credential-material-in-the-platform-additions-to-operations-37) | | | | |
| CA private key | `ao deploy` | Operator machine only | `pki/` | 5 years (§3.4) | New CA, overlap procedure |
| Leaf keys | `ao deploy` | `data-service`, `ingress-gateway`, `pgbouncer`, `postgres` | Docker secrets | 90 days | New leaf |
| Data-service JWT signing key | Data service | Data service | Memory | Every start | Tokens die |
| Scrub key (HMAC for placeholders, §4.4) | Harness | Harness | Memory, derived per incarnation | Every start | Placeholders change |

### 3.8 Incident procedure (suspected secret exposure)

1. `ao secret revoke <id>`: immediate, audited. If the Harness must keep running, rotate first (§3.6) and revoke A when B is active.
2. `ao secret rotate`.
3. Review `auth_events` for exchanges from unexpected sources or incarnations in the exposure period, and `ao_auth_denied_total`.
4. Treat everything the process could read as exposed: rotate provider and MCP keys (the Harness environment), and compare provider usage for the agent's key (§1.8) for spend nobody attributed.
5. If the host or Docker socket may be compromised, rotate the CA (§3.4) and every secret in §3.7, because that boundary is not defended (§3.9).
6. Record the incident in the audit log through the operator API.

### 3.9 Support policy (text to publish)

> **Identity and TLS: what is supported.** The `static` credential provider is a long-lived secret. It is supported for development and for Docker Compose deployments, **including Compose deployments that handle sensitive data**, on these terms: (1) the secret is generated by `ao deploy`, stored as a Docker secret file readable only by the agent container, and never placed in `agent.yaml`, environment variables, images or git; (2) it is rotated at least every 180 days and immediately after any suspected exposure; (3) every connection uses TLS verified against the deployment CA, whose key stays on the operator machine; (4) the Docker host and anyone who can read its files or use its Docker socket are inside the trusted computing base: the design does not defend against them; (5) access tokens are short-lived and bound to the credential that issued them, so revoking the credential revokes the tokens. Kubernetes ServiceAccount identity is a later milestone and is the recommended provider once a Kubernetes deployment exists. This policy limits what is supported; it does not say that Compose cannot be used in production.

## 4. Secret scrubbing

FB2-23: a pattern scrubber misses odd credentials and redacts commit SHAs the agent needs. FB-11 conditions: scrub before the model sees content, and scrubbed arguments must still match the approval hash. Decision 8: secrets are scrubbed before the model sees them and before storage.

### 4.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| FB2-23 | State it as best-effort | §4.1 statement |
| FB2-23 | A format allowlist so SHAs and similar values survive | §4.3 |
| FB2-23 | Keep credentials out of the workspace | §4.6 |
| FB-11 | Scrub before the model sees content, and before storage | §4.2 |
| FB-11 | Scrubbed arguments still match the approval hash | §4.5 |
| Decision 8 | Separate scrubbing for exported content | §6.3 |

**Statement (to publish).** Scrubbing is a best-effort risk reducer, not a guarantee. It removes (a) the exact values of secrets the Harness knows, in common encodings, and (b) strings in documented credential formats. It does not find secrets in arbitrary formats, secrets the model or a tool has transformed (base64, hex, reversed, split across lines or chunks), or personal data. **The security boundary for credentials is that they are not present anywhere the model or a tool can read** (§4.6). Scrubbing is the second line, not the first. It is not an erasure mechanism (maintainer decision 8 provides entry-level redaction for that).

### 4.2 Where scrubbing runs

| Point | What is scrubbed | Why there |
|---|---|---|
| P1 Ingestion | Every tool result, file read, MCP result, Work-item payload and Channel message, once, when it reaches the Harness and before it is appended to the Session or placed in a Context | The model never sees the raw value; the Session never stores it (decision 8). Later Context builds read the already scrubbed entries |
| P2 Model output | Tool-call arguments emitted by the model, before policy, approval, journal and execution; `remember` text; Run notes; Human-request text | A model that learned a value elsewhere cannot export it through an argument or into Memory |
| P3 Data service | Session entries, blob text, Facts at write, using the same rule set | Defence in depth if the Harness is bypassed or buggy; a second pass costs microseconds |
| P4 Telemetry export | Content attributes under the `content` profile, with a stricter pass (§6.3); nothing else carries content | Content leaves the boundary |
| P5 Logs | Exception messages and tracebacks, truncated to 512 characters, through the scrubber; log records carry identifiers, not content | Validation errors often echo their input |

Large results are scrubbed in segments of 64 KiB that overlap by 4 KiB, so a token or a PEM block (an RSA-4096 private key is about 3.2 KiB) split at a boundary is still seen. Binary blobs are not scrubbed (stated, not hidden). A scrubbed result records `scrub_version` and the number of hits per rule on the entry.

### 4.3 Rules, precedence and the format allowlist

The rule set is data, versioned (`scrub_rules.v1`), shipped in the contracts package so the Harness and the data service load the same table, and extendable by the operator in `scrub.yaml` (allow and deny entries, each with a reason). It is deliberately small.

Precedence, first match wins:

1. **Known secrets.** Exact-value match against the registry of every secret the process holds: provider keys, the data-service secret, MCP credentials, any injected credential. Matching covers the raw value and its base64, URL-encoded, JSON-escaped and shell-quoted forms. Registry values come from the `Secret` wrapper that loads configuration; secrets are only ever loaded from environment or secret files, so the registry is complete for what the Harness itself holds.
2. **Prefixed formats.** Documented token shapes, for example GitHub's `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` and `github_pat_` prefixes ([GitHub docs](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github)), cloud access-key prefixes, PEM private-key blocks, `Authorization:` and `Bearer` header values, URL userinfo (`scheme://user:password@host`), and JWT-shaped values.
3. **Keyed assignments.** A value of 8 or more characters assigned to a key whose name matches `password|passwd|secret|token|api[_-]?key|credential|private[_-]?key` (case-insensitive), in `KEY=value`, `key: value` and JSON forms, **unless** the value is a placeholder (`changeme`, `<…>`, `${…}`, `xxx…`, `example`) or is on the allowlist below.
4. **Format allowlist (preserved).** Values in these formats are never redacted by rules 3 or 5, whatever their entropy: 40- and 64-hex strings and `sha1:`/`sha256:`/`sha512:` digests (git object ids, image digests, content hashes), UUIDs, semantic versions, `sha512-…` and `sha256-…` integrity strings in lockfiles, and ULIDs. They are exempt from rule 2 too unless the prefix is a documented credential prefix, so a 40-hex value that happens to follow `ghp_` is still caught while a bare commit SHA is not.
5. **Entropy rule: off by default.** Entropy detectors are what redact commit SHAs: a hex-entropy plugin such as detect-secrets' default limit of 3.0 bits ([source](https://github.com/Yelp/detect-secrets/blob/master/detect_secrets/plugins/high_entropy_strings.py)) flags random hex strings, which a 40-character SHA is. The setting `scrub.entropy: off | keyed_only` exists; `keyed_only` applies an entropy threshold only to values under rule 3's key names. A plain high-entropy mode is not offered.

Replacement text is `[REDACTED:<rule_id>:<tag>]`, where `tag` is the first 4 hex characters of an HMAC of the value under the per-incarnation scrub key. The model can tell that two redactions are the same value without learning it. An operator-owned allowlist can exempt a pattern, with a reason, and `ao scrub test <file>` shows what the current rules do to a sample. A false positive costs the agent information; a false negative costs a credential, so rules 1 and 2 are strict and rule 3 is conservative.

### 4.4 Placeholders are not secret handles

The model cannot pass a redacted value back as an argument and have it replaced. Tools that need a credential get it from the Harness or a proxy, not from the model. This keeps the vault out of the trust surface and makes P2 simple: a placeholder in an argument is just text.

### 4.5 Approval hash and scrubbed arguments

The approval hash (CX-07, ADR-0016) is computed over **the exact bytes stored in the Session entry for the tool call**, which are the P2-scrubbed arguments:

```
args_hash = SHA-256( canonical_json(tool identity, definition_hash, scrubbed_arguments) )
```

- The policy check, the Human request shown through the operator surface (which renders from the stored entry, FB-02), the journal's argument hash, the approval's `args_hash` and the executed arguments are all the **same object**, produced once at P2. A model that tries to export a known secret in an argument sees it replaced before approval, and the operator approves what will actually run.
- `scrub_version` is recorded on the entry but is not part of the hash. After a park and resume the hash is recomputed from the stored entry, never by re-scrubbing, so a rule-set change between park and resume cannot invalidate an approval.
- A call whose arguments changed because of scrubbing is journaled with `scrubbed: true` and counted in `ao_scrub_hits_total{rule,point}`; it is not blocked, since the placeholder makes it harmless.

### 4.6 Keeping credentials out of the workspace and the runner

- The tool runner has no secrets: no environment secrets, no Docker secret mounts, `agent/` read-only (decision 6).
- Harness-side code never writes credentials into a workspace: the `Secret` type's `repr` and `str` are redacted; Extension tools receive credentials through the type, not as strings in arguments.
- File content the agent writes through `write` and `edit` is not rewritten by format rules (it could corrupt legitimate files), but a **known** secret in it is replaced (rule 1) and a hit on rules 1 to 3 is counted, journaled and surfaced in the Outcome.
- Git and registry credentials are held by the broker, which injects them for the declared destination; the workspace and the runner never see a token ([trust-and-egress.md §5.4, §6.4](trust-and-egress.md#64-credentials-for-stdio-servers)). No credential is written into `.git/config`, `.netrc`, `.npmrc` or `.pypirc` inside a workspace.
- Workspace content is external by default (ledger CX-03), so files read from a repository pass P1 like any other input; a credential committed to the repository is scrubbed from what the model sees if it matches rules 1 to 3, and not otherwise.

## 5. MCP and tool declarations

FB2-24: an upstream MCP change makes every tool undeclared across 20 agents and starts an approval storm. FB-15: Effect classes model integrity only, and a tool whose arguments leave the host is outbound communication even when read-only.

### 5.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| FB-15 | An `egress` flag on each tool alongside its Effect class | §5.2 |
| FB-15 | Classes declared by the operator; MCP annotations never trusted; undeclared means external plus egress | §5.2, §5.4 |
| FB-15 | Declarations bound to tool name and schema hash; a changed definition counts as undeclared | §5.3 |
| FB-15 | Egress approval is a decision at the sink on the destination allowlist and `auto_effects`: every credentialed effect not listed in `auto_effects` asks, whatever the Run's exposure; Channel deliveries and Outcome reports to outside recipients are egress | §5.2 (declaration side; policy in trust-and-egress.md §2) |
| FB2-24 | Pin MCP server versions | §5.5 |
| FB2-24 | A batch re-declaration command | §5.6 |
| FB2-24 | Approval-storm prevention | §5.7 |

### 5.2 Declaration record

Declarations are operator-owned (`tool-declarations.yaml`, loaded by `ao deploy` into the data service with an audit row). The Harness reads them as input and cannot edit them.

```yaml
servers:
  github-mcp:
    pin: { kind: image_digest, value: "sha256:…" }       # or package + version + integrity hash
    transport: stdio
    env: { GITHUB_TOKEN: { secret: ao_github_token } }  # reference by name, never a value
tools:
  - server: github-mcp
    name: search_issues
    definition_hash: "sha256:…"      # §5.3
    effect_class: read               # read | workspace | memory | external | destructive
    egress: true                     # arguments leave the host
    result_trust: external           # trust of the result (FB-04: the operator sets it per tool)
    declared_by: alice
    declared_at: 2026-12-15T10:02:11Z
```

- **MCP annotations are untrusted.** The MCP specification says clients **must** treat tool annotations as untrusted unless they come from trusted servers ([MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). Declarations never read `readOnlyHint` or its siblings. Annotations are included in the hash (so drift is visible) and never grant anything.
- **Undeclared.** A tool with no declaration matching its `(server, name, definition_hash)` is treated as `external` with `egress: true`. Default handling is stricter than that: see §5.7.
- Channel deliveries and Outcome reports to recipients outside the deployment are egress by definition; they are declared in the delivery policy (owned by the Channel spec), and the declaration schema above is what the policy engine consumes for tools. Whether egress approval fires depends on the destination allowlist and its `auto_effects`, not on the Run's exposure ([trust-and-egress.md §2.5](trust-and-egress.md#25-the-decision-table), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).

### 5.3 Definition hash

`definition_hash = SHA-256(JCS(d))`, where JCS is the JSON Canonicalization Scheme ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)) and `d` is the object

```json
{ "name": …, "title": …, "description": …, "inputSchema": …, "outputSchema": …,
  "annotations": …, "execution": … }
```

taken from the server's `tools/list` response, with absent fields omitted. These are the fields that reach the model or policy; `icons` and `_meta` are excluded from the hash and are never forwarded to the model. A change to the description counts: a rewritten description is a known injection vector. The pinned server identity (§5.5) is part of the declaration key, so the same tool name on a different server build does not match.

### 5.4 Runtime handling, including mid-Run changes

On connect, the Harness lists tools and computes hashes. For each tool: matching declaration, use it; none, apply §5.7.

If the server declared the `listChanged` capability and sends `notifications/tools/list_changed` ([MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)) while Runs are active, the Harness re-lists, recomputes hashes and **freezes the tool list of every in-flight Run**: a tool whose hash changed is disabled for the rest of those Runs (a call returns "tool changed, unavailable"), and the new definitions only reach the model on the next Run or configuration version. That prevents a definition from changing after it was approved, and it keeps the prompt-cache prefix stable. A parked approval for a call whose tool hash changed is invalidated on resume (CX-07).

### 5.5 Pinning MCP servers

- `tools.mcp_servers` entries must carry a `pin`. `ao deploy` rejects floating specifications such as `npx -y pkg` or an image tag without a digest. Allowed pins: an image digest; or a package name, exact version and integrity hash from a lockfile.
- The Harness (or whichever component launches the server) verifies the pin before it starts the process. The version the server reports in `initialize` is logged and compared with the pin, but it is server-supplied and never trusted for enforcement; the definition hash is the enforcement.
- Upgrading a server is an operator act: bump the pin, run the batch re-declaration (§5.6), deploy.

The pin and the hash are properties of the server artefact and its tools. stdio MCP servers run in their own container on a per-slot network behind the broker ([trust-and-egress.md §6](trust-and-egress.md#6-mcp-servers), [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md), [ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md)).

### 5.6 Batch re-declaration

`ao tools redeclare --server <id> [--agents a,b,c | --all]`:

1. launches the pinned server in the same sandbox class the runtime uses and lists its tools;
2. computes each tool's hash and diffs it against the current declarations;
3. classifies each difference:

   | Change | Handling |
   |---|---|
   | None | Nothing |
   | Annotations, title only | Carried over automatically (they grant nothing) |
   | Description, `inputSchema` or `outputSchema` changed | Printed as a field diff. Needs `--accept-changes` after the operator reviewed it; applies to every agent using this server pin |
   | New tool | Needs a class, an egress flag and a result trust: interactive, or `--from <file>` |
   | Tool removed | Declaration retired |

4. writes new declarations for the new hashes with `declared_by`, keeps the old ones for rollback, and bumps the configuration version for the affected agents.

Declarations are keyed by server pin, not by agent, so one review applies to all 20 agents that share the pin; each agent picks it up at its next `ao deploy`.

### 5.7 Preventing an approval storm

1. **Pins** stop upstream changes from arriving unattended (§5.5).
2. **Undeclared tools are withheld from the model by default.** The setting is `tools.undeclared: withhold | ask`; the default `withhold` is stricter than "external plus egress" since the model never sees the tool, so it can create no Human request. `ask` makes an undeclared tool callable with external-class approval, bound by the call's hash.
3. **Drift is raised once per server and version change**, not per call: `ao_mcp_declaration_drift_total{server}` and an alert, plus a single operator notification listing the changed tools. It does not create a Human request.
4. **Storm breaker.** If more than 10 Human requests for the same tool arrive within 10 minutes, the data service coalesces them into one operator notification with a count, and denies further requests for that tool with `reason = storm_breaker` until an operator acts or 60 minutes pass. Both thresholds are settings.

The limits on parked and pending requests per source belong to the Human-in-the-loop spec (CX2-07); this breaker is specific to tool declarations.

## 6. Observability operations

Maintainer decision 2 sets three telemetry profiles. This section defines what each emits, the span model, the metrics, the alert rules, the absence-based alerts, and the export limits.

### 6.1 Conditions closed

| Finding | Condition | Section |
|---|---|---|
| FB-19 | Long-parking spans split per active segment, with links | §6.2 |
| FB-19 | Defined metrics and example alert rules | §6.3 (metrics), §6.4 (rules) |
| FB-19 | Human requests that expire to deny emit an alert | §6.4 `AoHumanRequestExpiredDeny`, §6.2 |
| FB-19 | A reference-based visibility profile | §6.5 |
| FB2-25 | Operators can see content without choosing the `content` profile: a read-only viewer on the data service | §6.8 |
| FB-19 | The scheduler-heartbeat alert fires on absence, from the data service's last-seen record | §6.4 (`AoSchedulerStalled`) |
| FB-19 | `architecture.md` drops "defaults: both on"; choosing the capture profile states it voids the erasure guarantee | §6.5, §8.4 (text for the document owner) |
| CX-17 | Capture is an explicit, visible profile choice; unknown or default deployments content-off; no ambient exporter redirects content | §6.5, §6.7 |
| CX-17 | Content size and buffering limits enforced before export | §6.6 |
| CX-17 | Collector exposure, persistence, retention and erasure exclusion documented | §6.7 |
| CX-17 | Content mapping follows the pinned conventions version | §6.5 |

### 6.2 Spans

A Run can park for days. The Python SDK exports a span when it ends ([span lifetime](https://opentelemetry.io/docs/specs/otel/trace/api/)), so one Work-item-to-Outcome span would be invisible until the Run ends. Therefore:

- **One trace per active segment.** A segment is one continuous stretch of the Run executing: from claim or resume until park, completion or drain. Segment 1 is a child of the intake span (the Work item stores the `traceparent`). Segment *k* > 1 is a new root with **links** to the previous segment and to the Human-request span (Add Link, [trace API](https://opentelemetry.io/docs/specs/otel/trace/api/)). All segments carry `ao.run.id`. `[INFERENCE]` that a single trace spanning days exceeds the assembly windows of typical trace backends; links avoid depending on that.
- **Segments are indexed in the data service.** `run_segments(run_id, idx, trace_id, span_id, started_at, ended_at, end_reason, incarnation_id)` is written at segment start and end, so `ao inspect` can rebuild the chain even when a segment never exported.
- **Flush points.** The segment span ends and is force-flushed (bounded 5 s) at park, completion and drain. A crashed incarnation never exports its open segment span; its ended child spans (turns, model calls, tools) were already exported (the batch delay defaults to 5 s, [SDK env vars](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md)) and appear as children of a missing parent. The next incarnation's recovery segment links to the stored segment context. This limitation is stated, not hidden.
- **Parking is a span with explicit timestamps.** The data service emits `ao.human_request` when the request resolves (answered, denied, expired to deny, expired to default, cancelled), with `start = created_at` and `end = resolved_at` set explicitly. The span exists only after resolution, so nothing stays open for days. It links to the parked segment and to the resuming Work item.
- **Span set.**

| Span | Emitter | Interval | Key attributes (metadata profile) |
|---|---|---|---|
| `ao.trigger.intake` | Intake (data service or Harness) | Request to response | `ao.trigger.source`, `ao.trust.level`, `ao.intake.result`, `ao.work_item.id` |
| `ao.run.segment` | Harness | Claim or resume to park, complete or drain | `ao.run.id`, `ao.work_item.id`, `ao.session.id` (opaque UUID), `ao.segment.index`, `ao.segment.kind` (`initial`, `resumed_answer`, `resumed_recovery`), `ao.segment.end_reason`, `ao.config.version`, `ao.queue.wait_ms` |
| `ao.run.turn` | Harness | One turn | `ao.turn.index`, `ao.stop_reason` |
| `chat {model}` / `embeddings {model}` (GenAI) | Harness | Per attempt | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.*`, `ao.attempt.id`, `ao.attempt.state`, `ao.budget.charged_usd`, `ao.cache.read_tokens`, `ao.cache.write_tokens` |
| `execute_tool {tool}` | Harness | Per call | `gen_ai.tool.name`, `ao.effect_class`, `ao.egress`, `ao.approval.id`, `ao.journal.status`, `ao.scrubbed` |
| `ao.human_request` | Data service | Created to resolved | `ao.human_request.kind`, `ao.human_request.result`, `ao.human_request.wait_ms`, `ao.approver.principal` (opaque id) |
| `ao.compaction`, `ao.memory.job`, `ao.schedule.fire`, `ao.outbox.delivery` | Harness or data service | Per occurrence | kind, source or channel, result |

`ao.session.id` is the Session's UUID, **never the thread key**: a keyed thread's key can be an email address or a user id, which is personal data.

### 6.3 Metrics

Names are in Prometheus form. OTLP counters become `*_total` and unit `s` becomes `_seconds` under the OpenTelemetry compatibility rules ([Prometheus compatibility](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/compatibility/prometheus_and_openmetrics.md)). Resource attributes `ao.agent` and `service.name` (`ao-harness` or `ao-data`) become target labels. **Labels are bounded**: only operator-configured names (`source`, `schedule`, `tool`, `channel`, `server`) or fixed enumerations. Never `run_id`, `work_item_id`, `session_id` or any free text. `ao deploy` rejects configurations that would create more than 100 distinct values for any label.

| Metric | Type, unit | Labels | Source | Meaning |
|---|---|---|---|---|
| `ao_work_items{state}` | gauge | `state` queued, active, parked, blocked | data | Count by state |
| `ao_work_item_queue_age_seconds` | gauge | `priority` | data | Age of the oldest queued item, excluding items behind a parked thread |
| `ao_work_item_wait_seconds` | histogram | `source`, `priority` | data | Accepted to claimed. Buckets 1 s, 5 s, 30 s, 2 min, 10 min, 1 h, 6 h, 24 h |
| `ao_intake_total` | counter | `source`, `result` accepted, duplicate, rate_limited, shed, rejected_full | data | Intake decisions |
| `ao_runs_total` | counter | `outcome`, `stop_reason`, `trust` | harness | Finished Runs |
| `ao_run_duration_seconds` | histogram | `outcome` | harness | Active time, excluding parked time |
| `ao_run_slots` | gauge | `state` used, total | harness | `max_concurrent_runs` use |
| `ao_parked_runs`, `ao_parked_oldest_age_seconds` | gauge | | data | Parked Runs |
| `ao_parked_runs_limit` | gauge | | data | Configured bound (execution.md §6.5) |
| `ao_human_requests_total` | counter | `kind`, `result` answered, denied, expired_deny, expired_default, cancelled | data | Resolutions |
| `ao_human_request_wait_seconds` | histogram | `kind` | data | Created to resolved |
| `ao_journal_unknown`, `ao_journal_unknown_oldest_age_seconds` | gauge | `effect_class` | data | Unresolved `unknown` journal entries |
| `ao_tool_calls_total` | counter | `tool`, `effect_class`, `result` | harness | Calls |
| `ao_tool_call_duration_seconds` | histogram | `tool` | harness | Duration |
| `ao_approvals_pending` | gauge | | data | Open approval requests |
| `ao_budget_day_limit_usd`, `_spent_usd`, `_reserved_usd`, `_estimated_usd` | gauge | `scope` agent, objective, schedule, maintenance | data | Today's tallies |
| `ao_budget_attempts_total` | counter | `purpose`, `state` | data | Attempts by terminal state |
| `ao_budget_refusals_total` | counter | `reason` exhausted, unpriced_model, bound_unproven, input_bound_unavailable | data | Refused reservations |
| `ao_budget_bound_violation_total`, `ao_budget_price_mismatch_total` | counter | | data | §1.5, §1.2 |
| `ao_budget_unattributed_spend_usd` | gauge | | operator job | §1.8 |
| `ao_budget_provider_breaker_open` | gauge | `provider` | harness | §1.7 |
| `ao_limiter_wait_seconds` | histogram | `account`, `class` interactive, background | data | Time a call waited for admission. Buckets 0.1 s, 1 s, 5 s, 30 s, 2 min, 10 min |
| `ao_limiter_queue_depth` | gauge | `account` | data | Callers waiting for admission |
| `ao_limiter_utilisation_ratio` | gauge | `account`, `model_class`, `dimension` rpm, itpm, otpm | data | Debited over the effective limit |
| `ao_limiter_effective_rate_ratio` | gauge | `account`, `model_class` | data | Rate factor of §1.15.5 (1.0 is the configured rate) |
| `ao_limiter_denied_total` | counter | `account`, `reason` max_wait, spend_cap, unconfigured | data | Calls that did not get admission |
| `ao_limiter_provider_429_total` | counter | `account`, `model_class`, `kind` rate, spend_cap | data | Provider 429 responses reported by adapters |
| `ao_limiter_agent_share_ratio` | gauge | `agent` | data | An agent's admitted share over 5 minutes divided by its entitled share; below 1 while it has a backlog means it is being delayed |
| `ao_agent_database_state` | gauge | `agent`, `state` ok, schema_incompatible, unavailable | data | §2.11 |
| `ao_viewer_views_total` | counter | `result` ok, denied, not_found, rate_limited, audit_failed | data | Viewer requests (§6.8) |
| `ao_viewer_integrity_mismatch_total` | counter | | data | Reconstructed request differs from the recorded hash without a redaction to explain it |
| `ao_price_table_age_seconds` | gauge | | data | Since `valid_as_of` |
| `gen_ai.client.operation.duration` | histogram, s | GenAI attributes | harness | The standard GenAI client metric ([metrics conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md)) |
| `ao_model_tokens_total` | counter | `type` input, output, cache_read, cache_write | harness | Token usage by type |
| `ao_memory_backlog_jobs`, `ao_memory_backlog_oldest_age_seconds` | gauge | `kind` | data | §1.11 |
| `ao_memory_backlog_over_threshold_seconds` | gauge | | data | §1.11 |
| `ao_memory_held_pending`, `ao_memory_held_oldest_age_seconds` | gauge | | data | Items held for a deletion-related review (memory.md MEM-8) |
| `ao_memory_channel_enabled{channel}` | gauge | `channel` keyword, semantic, graph, time | data | 0 or 1 (FB-23) |
| `ao_component_last_seen_age_seconds` | gauge | `component` harness, scheduler, maintenance_worker, delivery_worker, intake | data | **Computed at scrape time from the database clock** (§6.4) |
| `ao_agent_desired_running` | gauge | | data | 1 unless an operator stopped the agent |
| `ao_schedule_overdue_seconds` | gauge | `schedule` | data | `max(0, now - next_fire_at)` for unclaimed due schedules |
| `ao_schedule_missed_total`, `ao_schedule_paused` | counter, gauge | `schedule`, `policy` | data | Missed-run policy applications |
| `ao_outbox_pending`, `ao_outbox_oldest_age_seconds` | gauge | `channel` | data | Delivery outbox |
| `ao_deliveries_total` | counter | `channel`, `result` | harness or data | Deliveries |
| `ao_data_requests_total`, `ao_data_request_duration_seconds` | counter, histogram | `route`, `status` | data | API |
| `ao_db_pool_in_use`, `ao_db_up` | gauge | | data | Database health |
| `ao_schema_version`, `ao_migration_steps{status}` | gauge | | data | §2.5 |
| `ao_client_last_seen_age_seconds` | gauge | `kind`, `version`, `support` | data | §2.4 |
| `ao_session_partitions_ahead_months` | gauge | | data | §2.5 |
| `ao_volume_free_ratio`, `ao_db_bytes`, `ao_blob_bytes` | gauge | `volume`, `kind` | data | Space (workspace and blobs measured by the data service and the Harness) |
| `ao_tls_certificate_not_after_timestamp_seconds`, `ao_tls_served_matches_disk` | gauge | `role`, `subject` | all | §3.5 |
| `ao_auth_denied_total` | counter | `reason` | data | §3.6 |
| `ao_mcp_tools{state}`, `ao_mcp_declaration_drift_total` | gauge, counter | `server`, `state` declared, undeclared, withheld, drifted | harness | §5 |
| `ao_scrub_hits_total` | counter | `rule`, `point` | harness, data | §4 |
| `ao_telemetry_profile{profile}` | gauge | `profile` metadata, reference, content | harness | 1 for the active profile |
| `ao_telemetry_dropped_total` | counter | `signal`, `reason` | harness | Spans or batches dropped (queue full, oversize) |
| `ao_harness_data_outage_exceeded_total` | counter | | harness | §2.6 |
| `ao_backup_last_success_timestamp_seconds`, `ao_backup_last_result` | gauge | | backup job | the backup tool of data-platform.md §5.3 (§7) |

### 6.4 Alert rules (examples)

Prometheus rule syntax; `for` delays and `keep_firing_for` are per the [alerting rules docs](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/). Thresholds are defaults for the team tier, not measured values.

**Why some alerts are computed in the data service.** A metric that the Harness exports disappears when the Harness dies, so "the scheduler stopped" cannot be detected by looking at what the Harness says. `absent()` returns 1 only when the vector has no elements ([function docs](https://prometheus.io/docs/prometheus/latest/querying/functions/)) and needs exact selectors, so a rule file is generated per agent by `ao deploy`. The absence signals therefore come from **last-seen records in the database**: the scheduler loop writes `component_heartbeats(component, incarnation_id, last_seen_at)` on every tick (at most every 15 s), the Harness's authenticated requests update its own row, and the data service exports `ao_component_last_seen_age_seconds = now() - last_seen_at` using the database clock at scrape time. The age therefore keeps growing while the component is dead, and a live data service is enough to alert. This heartbeat is observability only; it is unrelated to ownership (§0.2).

```yaml
groups:
- name: ao-liveness
  rules:
  - alert: Watchdog                       # always firing; routed to an external dead-man's-switch receiver
    expr: vector(1)
    labels: { severity: none }
  - alert: AoDataServiceDown              # one data service for the platform; its loss stops every agent
    expr: up{job="ao-data"} == 0 or absent(up{job="ao-data"})
    for: 2m
    labels: { severity: critical }
  - alert: AoHarnessSilent
    expr: ao_component_last_seen_age_seconds{component="harness"} > 300 and on(ao_agent) ao_agent_desired_running == 1
    for: 2m
    labels: { severity: critical }
  - alert: AoSchedulerStalled
    expr: ao_component_last_seen_age_seconds{component="scheduler"} > 180
    for: 2m
    labels: { severity: critical }
  - alert: AoScheduleOverdue
    expr: ao_schedule_overdue_seconds > 300
    for: 5m
    labels: { severity: warning }
- name: ao-work
  rules:
  - alert: AoQueueAgeHigh
    expr: ao_work_item_queue_age_seconds{priority="normal"} > 900
    for: 10m
    labels: { severity: warning }
  - alert: AoLimiterSaturated
    expr: ao_limiter_utilisation_ratio > 0.9
    for: 15m
    labels: { severity: warning }
  - alert: AoLimiterWaitHigh
    expr: histogram_quantile(0.95, sum by (le, account) (rate(ao_limiter_wait_seconds_bucket{class="interactive"}[10m]))) > 30
    for: 10m
    labels: { severity: warning }
  - alert: AoProviderSpendCap
    expr: increase(ao_limiter_provider_429_total{kind="spend_cap"}[5m]) > 0
    labels: { severity: critical }
  - alert: AoAgentDatabaseUnavailable
    expr: ao_agent_database_state{state!="ok"} == 1
    for: 5m
    labels: { severity: critical }
  - alert: AoViewerAuditFailure
    expr: increase(ao_viewer_views_total{result="audit_failed"}[10m]) > 0
    labels: { severity: critical }
  - alert: AoJournalUnknownStale
    expr: ao_journal_unknown_oldest_age_seconds > 3600
    labels: { severity: warning }
  - alert: AoHumanRequestExpiredDeny         # FB-19: an expiry that denies must not pass silently
    expr: increase(ao_human_requests_total{result="expired_deny"}[15m]) > 0
    labels: { severity: warning }
  - alert: AoParkedNearLimit
    expr: ao_parked_runs / ao_parked_runs_limit > 0.8
    for: 10m
    labels: { severity: warning }
- name: ao-budget
  rules:
  - alert: AoBudgetNearLimit
    expr: ao_budget_day_spent_usd{scope="agent"} / ao_budget_day_limit_usd{scope="agent"} > 0.8
    for: 5m
    labels: { severity: warning }
  - alert: AoBudgetEstimatedShareHigh
    expr: ao_budget_day_estimated_usd{scope="agent"} > 1 and ao_budget_day_estimated_usd{scope="agent"} / ao_budget_day_spent_usd{scope="agent"} > 0.1
    for: 30m
    labels: { severity: warning }
  - alert: AoBudgetBoundViolation
    expr: increase(ao_budget_bound_violation_total[1h]) > 0
    labels: { severity: warning }
  - alert: AoBudgetUnattributedSpend
    expr: ao_budget_unattributed_spend_usd > 0
    labels: { severity: critical }
  - alert: AoProviderBreakerOpen
    expr: ao_budget_provider_breaker_open == 1
    for: 15m
    labels: { severity: warning }
  - alert: AoPriceTableStale
    expr: ao_price_table_age_seconds > 90 * 86400
    labels: { severity: warning }
  - alert: AoMemoryBacklogStuck               # maintainer decision 3
    expr: ao_memory_backlog_over_threshold_seconds > 86400
    labels: { severity: warning }
- name: ao-platform
  rules:
  - alert: AoTlsCertExpiringSoon
    expr: (ao_tls_certificate_not_after_timestamp_seconds{role!="trust_anchor"} - time()) < 21 * 86400
    labels: { severity: warning }
  - alert: AoTlsCertExpiryCritical
    expr: (ao_tls_certificate_not_after_timestamp_seconds{role!="trust_anchor"} - time()) < 7 * 86400
    labels: { severity: critical }
  - alert: AoTlsCaExpiring
    expr: (ao_tls_certificate_not_after_timestamp_seconds{role="trust_anchor"} - time()) < 180 * 86400
    labels: { severity: warning }
  - alert: AoTlsServedMismatch
    expr: ao_tls_served_matches_disk == 0
    for: 10m
    labels: { severity: warning }
  - alert: AoClientVersionSkew
    expr: ao_client_last_seen_age_seconds{support=~"deprecated|unsupported"} < 86400
    for: 1h
    labels: { severity: info }
  - alert: AoMigrationStepFailed
    expr: ao_migration_steps{status="failed"} > 0
    for: 5m
    labels: { severity: critical }
  - alert: AoPartitionsAheadLow
    expr: ao_session_partitions_ahead_months < 1
    labels: { severity: critical }
  - alert: AoVolumeFreeLow
    expr: ao_volume_free_ratio < 0.15
    for: 10m
    labels: { severity: warning }
  - alert: AoOutageWindowExceeded
    expr: increase(ao_harness_data_outage_exceeded_total[1h]) > 0
    labels: { severity: critical }
  - alert: AoMcpDeclarationDrift
    expr: increase(ao_mcp_declaration_drift_total[1h]) > 0
    labels: { severity: warning }
  - alert: AoTelemetryContentProfile         # visibility of a decision that voids erasure for exported content
    expr: ao_telemetry_profile{profile="content"} == 1
    labels: { severity: info }
  - alert: AoBackupStale                      # backup tool: data-platform.md §5.3
    expr: time() - ao_backup_last_success_timestamp_seconds > 2 * 86400
    labels: { severity: critical }
```

`AoHumanRequestExpiredDeny` is paired with a **notification, not only a metric**: the data service, in the same transaction that applies the expiry deny, writes an `alert` delivery to the operator recipients in the outbox (the parked Run's tool call is denied and the Run continues on the denial).

### 6.5 The three profiles

| | `metadata` (default) | `reference` | `content` (opt-in) |
|---|---|---|---|
| Chosen how | Any deployment that does not choose, and any unrecognised value | `telemetry.profile: reference` | `telemetry.profile: content` in `agent.yaml` **and** an operator-owned entry in `grants.yaml` naming the endpoint (`telemetry_content_export`) |
| Spans | Attribute allowlist (§6.2): identifiers, enumerations, counts, durations, costs, and `ao.viewer.path` (§6.8). No prompts, completions, tool arguments or results, file paths, URLs, error text | `metadata` plus `ao.entry.seq` for each request and response entry and `ao.journal.key` for tool calls (the Session id is already carried, §6.2) | `reference` plus the GenAI content attributes |
| Content in spans | None | None; content is **fetched** through the viewer or `ao inspect` (§6.8), under principal authentication, grants, redaction and deletion | `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, `gen_ai.tool.definitions`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`, retrieval and memory attributes |
| Deletion and erasure | Nothing to erase | Referenced entries follow erasure; an erased entry renders as erased | **Exported content is outside the deletion, grant and backup boundary** |
| Startup | Info log | Info log | **Warning, text below** |

**Content-capture attributes follow the pinned conventions.** The GenAI conventions are in `Development` status and put content on span attributes (and optionally events) that are gated by one explicit configuration option ([GenAI spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md)). The list above is the set that capture configuration governs in that document. TD-20 keeps the names in `ao_harness.observability.genai`, pinned to a conventions version recorded in the resource attribute `ao.semconv.version`; moving the pin updates the allowlist and the content mapping together. The conventions say instrumentations should not capture content by default and require explicit opt-in ([GenAI spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md)); `metadata` is the default for that reason.

**Startup warning, `content` profile (text).**

> Telemetry profile `content` is active. Prompts, model outputs, tool arguments and tool results are exported to `<endpoint>`. That content is **outside this agent's deletion, grant and backup boundary**. Deleting a Session, redacting an entry or erasing a subject will **not** remove it from `<endpoint>` or anything downstream. Secret scrubbing for exported content is best-effort. Use `reference` for visibility that follows erasure.

It is also written to the audit log, shown in `/status` and exported as `ao_telemetry_profile{profile="content"} 1`. The data service records `telemetry_profile_history(profile, from, to, endpoint_hash)` so an erasure report can state which periods had content export.

**No ambient exporter.** The Harness builds its exporters itself from `telemetry.endpoint` and the operator's CA setting. It ignores `OTEL_EXPORTER_OTLP_*` and `OTEL_TRACES_EXPORTER` variables from the environment, so a stray variable cannot redirect spans. `ao deploy` rejects `content` without the matching `grants.yaml` entry; if the Harness finds a mismatch at runtime it falls back to `metadata` and logs at error level. An allowlist exporter wrapper applies the profile's attribute allowlist at the **export boundary** of every exporter, not in instrumentation, because auto-instrumentation libraries add attributes such as `url.full` and header values that this design does not control.

**The viewer closes FB2-25.** FB2-25 found that `reference` gave content only through `ao inspect` against twenty endpoints, so operators would choose `content`. With one data service for the platform (Topology A) there is one viewer endpoint for all agents, specified in §6.8. The `AoTelemetryContentProfile` alert and the startup warning still keep a `content` choice visible.

**Error text and metrics.** Error spans carry an error class and code, not messages. Metrics never carry content in any profile.

### 6.6 Export size limits

Defaults, so that export cannot silently drop or balloon. The SDK defaults are "no limit" for attribute value length and 128 attributes, events and links ([SDK env vars](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md)), and the batch processor counts spans, not bytes.

| Limit | `metadata` / `reference` | `content` |
|---|---|---|
| Max attribute value length | 256 characters | 8,192 for content attributes, 256 for all others |
| Content bytes per span (sum) | 0 | 24 KiB, truncated proportionally with `ao.content.truncated=true` and `ao.content.original_bytes` |
| Max attributes, events, links per span | 64, 16, 8 | 96, 16, 8 |
| `max_export_batch_size` (spans) | 256 | 64 |
| `max_queue_size` (spans) | 2,048 | 1,024 |
| Worst-case batch size | about 256 × 4 KiB ≈ 1 MiB | about 64 × (24 + 4) KiB ≈ 1.8 MiB |
| Worst-case queue memory | about 8 MiB | about 28 MiB |

The worst-case batch is checked against the receivers: gRPC's default maximum receive size is 4 MiB ([grpc-go](https://pkg.go.dev/google.golang.org/grpc#MaxRecvMsgSize)), and the collector's HTTP receiver defaults to 20 MiB ([confighttp](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/confighttp/README.md)); the receiver's gRPC limit is configurable through `max_recv_msg_size_mib` ([configgrpc](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/configgrpc/README.md)). Batches stay under 4 MiB so that defaults work, and `ao deploy` warns when the configured values could exceed the receiver's limit. When the queue is full, spans are dropped oldest-first and counted in `ao_telemetry_dropped_total`; the Run is never blocked by telemetry. Content is truncated **before** it enters the queue, never after. Traces are sampled with `parentbased_always_on` by default (`telemetry.sample_ratio` to change), since volume at the ADR-0015 targets is low. The `ao inspect` and Session-export commands cap output to 64 MiB per invocation unless `--all` is given.

### 6.7 Collector exposure, persistence, retention and erasure (document for operators)

- The collector is operator-owned infrastructure outside the data layer. In `content` it holds data that the deletion cascade, grants and backups do not cover.
- Document, per deployment: who can query it, where it persists data, retention (recommended no longer than the Session erasure target), whether it is backed up, and which other systems receive from it.
- OTLP uses TLS and an operator-configured CA (§3.2); there is no plaintext option.
- The erasure guarantee of maintainer decision 8 lists the `content` profile as an exclusion. An `ao delete` report states the profile history (§6.5) and names the endpoints that may hold exported content.
- Orchestrator-side copies are a separate exclusion. Receivers learn of an erasure through the `erasure` callback (orchestration-and-operators.md §4.1).

### 6.8 Run viewer (maintainer decision 2; closes FB2-25)

**What it is.** `GET /viewer/runs/{run_id}` on the platform data service: a read-only page (HTML, or JSON with `?format=json`) that shows, for every model call of a Run, exactly what was sent to the provider and what came back. It works in every telemetry profile and exports nothing: the content stays inside the deletion, grant and backup boundary, which is why `reference` plus the viewer is the recommended way to get visibility. `ao inspect` is the CLI over the same operator API (`GET /v1/operator/inspect/…`), for scripts; it needs a principal login.

**What is stored so that "exactly" is true.**

```sql
attempt_payloads(attempt_id uuid primary key references attempts,
  request_manifest jsonb,        -- ordered segment references and parameters (below)
  request_sha256 bytea,          -- hash of the canonical request body that was handed to the SDK
  request_bytes bigint,
  response_blob_sha256 bytea null,   -- assembled provider message; the Session response entry references the same blob
  response_bytes bigint null,
  request_headers jsonb,         -- allowlisted: API version, beta flags; never credentials
  response_headers jsonb null,   -- allowlisted: request id, rate-limit headers, retry-after
  adapter_version text, render_version text);
```

- **Request.** The canonical request is the adapter's request object (model, system prompt, tool definitions, messages, `max_tokens` as granted, thinking settings, cache-control markers) serialised with JCS ([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)); `request_sha256` is its hash. The content was already scrubbed at ingestion and on model output (§4.2), so the viewer shows what the model saw, not raw values.
- **Manifest, not copies.** `request_manifest` lists segments by reference to Session entries (entry id plus how the Context policy rendered it: as is, tool result cleared, compaction summary) and to blobs, plus the parameters. Consecutive calls of a Run share a prefix, so a manifest is stored as a delta (`base_attempt_id`, `keep_prefix`, appended segments), with a full manifest at the start of a Run and after each compaction or Context reset, and at least every 20 attempts. The viewer renders from the entries, so an **erased or redacted entry shows as erased** and the page never holds a second copy of content that the deletion cascade must chase. After rendering, the viewer re-hashes the reconstructed request: a mismatch explained by redacted or erased entries is displayed as such; any other mismatch increments `ao_viewer_integrity_mismatch_total` and is shown as an integrity warning.
- **Response.** The assembled provider message (content blocks including thinking blocks as returned), stop reason, usage and request id. Raw server-sent events are not kept. A failed or unknown attempt has a request and its state but no response.
- **Size** `[INFERENCE]`: new bytes per call are the response, the appended segments (the Session's own growth) and a manifest delta of about 0.3 to 1 KB, so manifests cost about 3 to 10 MB a day per agent at 10,000 calls. The load test measures it. Retention follows the Session; deleting a Session deletes its payload rows and releases the blobs for garbage collection; payload rows and blobs are in the backup manifest (R-B8).

**The page.** Run header (agent, Work item, Trigger source, trust level, Outcome, config version, Budget used, segments). Then per segment and turn, per attempt: state (`reserved`, `settled`, `settled_estimated`, `reconciled`, `released`), model requested and served, price version, `max_tokens` requested and granted, thinking settings, latency, limiter wait, usage by type, charged amount and whether it is estimated, stop reason, provider request id. The request is shown as the messages new since the previous call, with an expander for the full request; the response blocks follow; tool calls link to their journal entries and approval records. Parked periods appear as gaps between segments with the Human request linked.

**Authentication and authorisation.** A principal token (§3.6a) with role `viewer` or above whose `agent_scope` includes the Run's agent. Agent and service credentials get 403 `principal_required`. A Run outside the principal's scope, or one that does not exist, gets 404, so existence is not disclosed. The browser session cookie is `HttpOnly; Secure; SameSite=Strict`; tokens are never accepted in a query string. The route is served only on the operator-facing listener, never on one the Harness can reach. *Depends on pending decision: ingress and listener split (FB2-06).* The run directory that maps `run_id` to an agent is platform-level state (R-G11); `?agent=` is the fallback when it is absent.

**Audit.** Every request is appended to the chained audit log **before** any content is returned; if the append fails, the response is 503 and nothing is shown (`result = audit_failed`). Fields: time, principal, `auth_method`, session id, agent, `run_id`, `attempt_id` when given, the parts viewed (page, request, response, download), bytes returned, source address, a hash of the user agent, and the result (`ok`, `denied`, `not_found`, `rate_limited`). Denied requests are audited too. Per principal: at most 60 page views and 20 full-payload downloads a minute. `ao audit viewer --principal … --since …` lists views; an unusual volume is a review item, not a metric label (principals are not metric labels).

**Rendering is hostile-content safe.** Run content is attacker-influenced and operators read it. The page is server-rendered with no scripts and uses `<details>` for expanders. Content is HTML-escaped and shown as text; it is never interpreted as Markdown or HTML, links in it are not made clickable, and nothing in it is fetched. Headers: `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'none'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. Limits: a page is at most 2 MiB, one message is rendered up to 64 KiB with a download link for the rest, and downloads are attachments of type `application/json`.

**Link from traces.** Every span in the set of §6.2 that belongs to a model call or a segment carries `ao.viewer.path = /viewer/runs/{run_id}?attempt={attempt_id}` (segment spans carry the path without `attempt`), and the resource carries `ao.viewer.base_url` from `telemetry.viewer_base_url`. A path and identifiers are not content, so they are on the allowlist of **all three** profiles. Run ids are random UUIDs and knowing one grants nothing without authentication. Trace backends that support configurable links from attributes (for example Grafana data links) can make it clickable `[UNVERIFIED]`.

**Non-goals.** The viewer edits nothing, replays nothing and approves nothing (approval views are rendered by the data service under the Human-in-the-loop spec). There is no cross-Run search; that is `search_sessions` and Memory.

**Tests.** Audit failure returns 503 and shows nothing; a service token gets 403 and an out-of-scope principal 404; an HTML or script payload in a tool result is inert; a redacted entry renders as erased and does not raise the integrity counter; an altered stored segment raises it; a `content`-profile-off deployment still has working viewer links.

## 7. Acceptance criteria for `docs/design/data-platform.md`

Backup and restore, cluster resource governance, PgBouncer and Postgres configuration, and the placement of platform-level state belong to [data-platform.md](data-platform.md) (maintainer decision 4). Topology A is decided: one data service, one Postgres server with a database per agent, behind PgBouncer. That document replaces the requirements below with mechanisms and traces each item in its §11. **The list remains its acceptance criteria**: each item is traced to a finding, and a design that does not meet one is not accepted. Where an item touches §1 to §6, the hook is given.

What Topology A changes for those criteria: every agent database is in one cluster, so a physical cluster backup restores every agent (R-B1); one data service process serves all agents and holds in-memory state (R-G10); PgBouncer is in the request path (R-G7); platform-level state exists outside the per-agent databases (R-G11).

**Backup and restore (maintainer decision 1; CX2-01, CX2-04, FB2-07)**

| # | Requirement | Hook |
|---|---|---|
| R-B1 | **The restore unit is one agent.** Restoring agent A changes no other agent's database state. PostgreSQL's physical backup restores an entire cluster, not a subset ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)), and all agents share one cluster, so the procedure must be per-agent logical snapshots coordinated with the workspace capture and blob pins, or recovery of the cluster backup into an isolated temporary cluster followed by extraction of the selected agent. In-place physical restore of the cluster is not acceptable because it rolls back every other agent. The procedure states its scratch capacity and its recovery bound | CX2-04, FB2-07 |
| R-B2 | **The checkpoint is one set**: database snapshot, workspace snapshot and blob manifest share a checkpoint ID, captured inside the bounded pause (about 2 minutes, decision 1). The capture time must be **measured on the supported Compose storage**, not assumed. Abandoned captures are counted, and a freshness alert fires after N consecutive failures; "give up and retry" must not silently become "no backups" | CX2-04, FB2-07 |
| R-B3 | **Restore enters a fail-closed recovery mode.** While in it: schedule catch-up is disabled; ordinary intake is rejected or held; outbox delivery is paused; spending is blocked (R-B4); every Work item unfinished at the checkpoint is blocked for review (decision 1). Mode exit is an explicit operator act (`ao restore --release`) after reconciliation | CX2-01 |
| R-B4 | **Spend after the checkpoint is lost with the database.** After a restore the restored day's remaining Budget is zero until the operator reconciles with the provider's usage report for the agent's key (§1.8) or explicitly accepts a spend floor. This is what makes a daily cap, where one is set, survive a restore | CX2-01, §1.8 |
| R-B5 | **The external security ledger holds** erasures, revoked credentials and rotations (§3.6), Memory review decisions, consumed approvals, **dedup keys, schedule fire records, correlation bindings (keyed hash), `result_id`s, delivery and acknowledgement receipts and the daily Budget high-water mark** (data-platform.md §5.4). Its write order is: ledger first, then the database commit that makes the change visible. After a restore it is replayed idempotently. Keys are hashed so that the ledger itself does not hold the erased subject (FB2-20) | CX2-01, FB2-07, §3.6 |
| R-B6 | **Work absent from the restored database is still handled.** Work accepted and completed after the checkpoint no longer exists. Operation identities in the ledger (dedup keys, fire records) stop schedules and orchestrator retries from recreating it; deliveries completed after the checkpoint are not retransmitted blindly (the outbox is paused and reconciled against the receiver's receipts) | CX2-01 |
| R-B7 | **Test the actual arrangement.** Restore tests run against the real Compose storage layout and measure the pause, the capture time and the recovery time, including workspace alignment | CX2-04 |
| R-B8 | **Viewer payloads and platform state are in the checkpoint.** `attempt_payloads` and the blobs they reference are in the backup manifest and the blob pins, and are counted in the per-agent byte quotas (R-G3); the platform-level state of R-G11 is restored consistently with the agent it describes | §6.8, R-G11 |

**Cluster resource governance (CX2-05, FB2-09)**

| # | Requirement | Hook |
|---|---|---|
| R-G1 | **Connection budget.** Postgres `max_connections` (default 100, [runtime-config-connection](https://www.postgresql.org/docs/18/runtime-config-connection.html)) must cover PgBouncer's server connections for all agent databases (`default_pool_size` and `max_db_connections` per database, [config](https://www.pgbouncer.org/config.html)), the direct connections (migration runners, operator tools) and a reserve. Each agent role gets `CONNECTION LIMIT` and `statement_timeout` / `idle_in_transaction_session_timeout` via `ALTER ROLE … SET` ([ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html)). `ao deploy` computes and prints the allocation for 20 agents | CX2-05, FB2-09 |
| R-G2 | **Storage headroom and WAL.** If the file system holding `pg_wal` fills, PostgreSQL does a PANIC shutdown, and WAL keeps accumulating while archiving fails ([continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)). Therefore: archive failures and `pg_wal` size alert; a shared-volume free-space reserve; admission cutoffs at defined free-space levels (data services reject ingest-heavy writes with 503 first, control operations last) | CX2-05 |
| R-G3 | **Per-agent byte quotas** for Session bytes, blob bytes and retained evidence, enforced by the data service (PostgreSQL has no per-database quota `[INFERENCE]`), measured by `ao_db_bytes` and `ao_blob_bytes`, rejected before acceptance | CX2-05, FB2-09 |
| R-G4 | **Scheduling of heavy operations across agents.** Index builds, `maintenance_work_mem` use, migrations and backfills take a cluster-wide slot (one concurrent HNSW build per cluster by default) so one agent's maintenance cannot starve the others. Session-level advisory locks per database cannot provide that on their own | CX2-05, §2.5 |
| R-G5 | **Aggregate admission.** Intake, upload and query concurrency have aggregate limits as well as per-agent ones | CX2-05 |
| R-G6 | **Abusive-agent load test.** One deliberately abusive or malfunctioning agent, with the others at their targets, must not push any other agent beyond its stated degradation limits | CX2-05 |
| R-G7 | **Pooler compatibility.** PgBouncer is in the request path. In transaction mode it does not support `SET`, `LISTEN` or session-level advisory locks ([features](https://www.pgbouncer.org/features.html)); the request path uses none of them, the migration job uses a direct connection, and the service uses no `LISTEN` at all (data-platform.md T2). TLS is set explicitly on both PgBouncer hops, because client TLS is off by default and the server mode defaults to `prefer` ([config](https://www.pgbouncer.org/config.html)). The prepared-statement policy is chosen (§2.11) | §2.2, §2.11, §3.2 |
| R-G8 | **Version coupling is explicit.** Extension binaries, `shared_preload_libraries` and the Postgres major version are properties of the server. Agents that share a server share their upgrade events: the compatibility matrix in `schema_migrations` records extension ranges, and `ao deploy --plan` checks every agent on the server before an extension or major upgrade | FB2-09, §2.9 |
| R-G9 | **Ownership.** One artefact owns each shared server (its repository, its upgrades, its backups). Template-derived agent repositories do not each assume ownership of a server they share | FB2-09 |
| R-G10 | **The data service is a single process with in-memory state**: the JWT signing key, credential and principal tables, and the shared limiter (§1.15). The platform document states that exactly one instance runs (no replicas until that state is externalised), what restart does (limiter warm-up of 60 s at 50%, token re-exchange with jitter), and the data service's recovery objective, since its availability is every agent's | §1.15.7, §2.6, §2.11, §3.6 |
| R-G11 | **Platform-level state has a home.** The credential registry, principal and grant tables, `operator_events` and viewer audit, the run directory (`run_id` to agent), and the price and limiter configuration live in a platform control schema or database. The document says where, how it is backed up and restored consistently with agent restores, and how the external security ledger covers it (R-B5) | §1.15.2, §3.6a, §6.8 |

## 8. Commands, files and settings

### 8.1 Commands introduced here

| Command | Purpose | § |
|---|---|---|
| `ao deploy [--plan] [--finalize]` | Provision database, PKI, secrets; load prices, declarations, schedules; run expand migrations; validate settings; render alert rules; record the rollback floor | 2, 3, 1.2 |
| `ao-data migrate [--online] [--check]` | Run migrations and online steps | 2 |
| `ao pki renew`, `ao pki rotate-ca`, `ao deploy status` | Certificates | 3 |
| `ao secret rotate`, `ao secret revoke` | Credentials | 3 |
| `ao budget memory-boost`, `ao budget reconcile` | Maintenance floor, reconciliation | 1 |
| `ao tools redeclare`, `ao tools diff` | MCP declarations | 5 |
| `ao scrub test` | Check rules against a sample | 4 |
| `ao inspect` | CLI over the viewer's operator API (§6.8); needs a principal login | 6 |
| `ao operator add`, `ao operator disable`, `ao operator grant` | Operator principals | 3 |
| `ao audit viewer` | List viewer reads by principal and time | 6 |
| `ao limiter status` | Per-account utilisation, queues, cool-downs, per-agent share | 1 |

### 8.2 `agent.yaml` additions (starting shape)

```yaml
timezone: Europe/Berlin
model: { provider: anthropic, id: claude-sonnet-4-6, thinking: medium }
embedding: { provider: openai-compatible, id: text-embedding-3-small, endpoint_env: AO_EMBED_URL }
memory: { model: claude-haiku-4-5 }
budgets:
  run: { max_turns: 40, max_cost_usd: 0.50, max_minutes: 30 }   # about 20 calls and $0.21 per Run at the assumed price (§1.14)
  # daily: { agent_usd: 50.00 }               # no daily limit by default; set one to get a hard cap (§1.14)
  call: { max_output_tokens: 8192 }
  memory:
    floor_pct: 10
    release_at: "18:00"
    boost_max_pct: 30
    backlog_alert: { pending_jobs: 200, max_age: 24h }
  provider:
    retry: { max_attempts: 3 }
    breaker: { unknown_attempts: 3, within: 5m, pause: 10m }
cache: { ttl: 5m }                            # per source overridable; 1h doubles the write price
tools:
  undeclared: withhold                        # or ask
  mcp_servers:
    github-mcp: { pin: { kind: image_digest, value: "sha256:…" }, transport: stdio }
lifecycle: { drain_timeout: 120s, outage_window: 15m }
telemetry:
  profile: metadata                           # metadata | reference | content
  endpoint: https://otel.internal:4317
  viewer_base_url: https://ao.example.internal   # base for ao.viewer.path links (§6.8)
  sample_ratio: 1.0
scrub: { entropy: off }                       # off | keyed_only
```

`telemetry.capture_content` and `scrub_secrets` in the current `architecture.md` example are replaced by `profile` and `scrub`.

### 8.3 Roadmap placement

[docs/roadmap.md](../roadmap.md) places the work. This specification assumes the following exists when the first Compose stack runs (M1), because earlier milestones need it: the `ao deploy` core (PKI, secrets, database provisioning, `migrate`, price-table loading), attempt records and reservations (M1's per-Run Budget with "durable reservations"), the `metadata` profile, scrubbing P1 to P3, and the `schema_migrations` phase headers. Operations features that can wait for operations hardening (M7): online-step tooling beyond the first index, reconciliation, rotation commands, `reference`/`content` profiles, the rollout tests of §2.10. `ao tools redeclare` belongs with tool declarations (M4).

### 8.4 Amendments to other documents

- `architecture.md`, Observability row: replace "Content capture and secret scrubbing are separate settings (defaults: both on)" with: "Telemetry has three profiles: `metadata` (default), `reference`, `content` (opt-in, voids the erasure guarantee for exported content); see operations.md §6."
- `technical-decisions.md` TD-4: the runner records a phase per migration and checks compatibility ranges instead of "refuse a schema newer or older" (§2.3); TD-8: static secrets are described by the support policy in §3.9; TD-13 and TD-2 lose their pgmq content (ADR-0012 as amended).
- Glossary: add **Attempt** (one network try of a model or embedding call, with a reservation) and **Incarnation** (one run of the Harness process, per the ownership spec) if the owners accept them.
- `adr/0015-load-target-team-tier-external-orchestration.md`: carries the maintainer's later figures (500 Runs, 10,000 calls, 10 Triggers a second, 20 agents per platform), no default daily Budget, and Topology A (§0.4). Applied.

## 9. Findings closed

| ID | Where |
|---|---|
| CX-10 | §1.2 to §1.10 |
| FB-12 | §1.2, §1.5, §1.6, §1.8, §1.11 |
| FB-23 (pricing, backfill, visibility of the disabled channel) | §1.12, §6.3 |
| CX-15 | §2.3 to §2.5, §2.8, §2.10 |
| FB-13 | §2.4, §2.5, §2.6, §2.7 |
| CX-18, FB-20 | §2.9 (moot by ADR-0015; pgvector discipline stated) |
| FB-21 (DDL placement) | §2.2, §2.5 |
| FB2-26 | §3.2 to §3.5 |
| CX-19 | §3.6, §3.8, §3.9 |
| FB-14 (secret parts) | §3.2, §3.6, §3.9 |
| FB2-23 | §4 |
| FB-11 (scrubbing and approval-hash parts) | §4.2, §4.5 |
| FB2-24 | §5.5 to §5.7 |
| FB-15 (egress flag and declaration binding) | §5.2 to §5.4 |
| FB-19 | §6.2 to §6.5 |
| CX-17 | §6.5 to §6.7 |
| FB2-13 (consumed) | §0.2, §1.9, §2.6, §2.7 |
| CX2-01, CX2-04, CX2-05, FB2-07, FB2-09 (requirements only) | §7 |
| FB2-08 (Budget defaults and provider limits; the load-test and storage parts belong to the capacity model) | §1.14, §1.15 |
| FB2-15 (identity model and approver identity) | §3.6a |
| FB2-25 | §6.8 |

## 10. Open

| Item | What is open | Written to work either way |
|---|---|---|
| Erasure outside the platform (CX2-08, FB2-20) | Orchestrator-side and downstream copies | Telemetry exclusion text (§6.7); the `erasure` callback tells receivers |
| Postgres major version | Chosen on its merits | Statements here are verified against 18 and `[UNVERIFIED]` for 19 (§2.9) |
| Roadmap placement of individual commands (FB2-18, FB2-19) | Owned by docs/roadmap.md | §8.3 states the assumption |

Everything listed in §0.3 as pending was settled; see there.

Unverified items in this document, for the sandbox spike or implementation: the unbilled HTTP statuses (§1.4); build time of an HNSW index at 1M vectors (§2.5); name-constraint enforcement through Python's `ssl` (§3.2); whether a replaced bind-mounted secret file is visible to a running container (§3.3); live certificate reload in the data service's HTTP server (§3.4); behaviour on PostgreSQL 19 (§2.9); `SET LOCAL` behind PgBouncer in transaction mode (§2.11); the fairness bounds of §1.15.4 until the abusive-agent load test measures them; clickable trace links in the backend (§6.8).

## Sources

PostgreSQL 18 documentation: [CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html), [Table partitioning](https://www.postgresql.org/docs/18/ddl-partitioning.html), [ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html), [REINDEX](https://www.postgresql.org/docs/18/sql-reindex.html), [pg_index](https://www.postgresql.org/docs/18/catalog-pg-index.html), [pg_inherits](https://www.postgresql.org/docs/18/catalog-pg-inherits.html), [pg_constraint](https://www.postgresql.org/docs/18/catalog-pg-constraint.html), [progress reporting](https://www.postgresql.org/docs/18/progress-reporting.html), [client settings (`lock_timeout`)](https://www.postgresql.org/docs/18/runtime-config-client.html), [connection settings](https://www.postgresql.org/docs/18/runtime-config-connection.html), [ALTER ROLE](https://www.postgresql.org/docs/18/sql-alterrole.html), [SSL setup](https://www.postgresql.org/docs/18/ssl-tcp.html), [libpq SSL](https://www.postgresql.org/docs/18/libpq-ssl.html), [protocol message formats](https://www.postgresql.org/docs/18/protocol-message-formats.html), [continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html). Others: [pgvector README](https://github.com/pgvector/pgvector), [PgBouncer feature map](https://www.pgbouncer.org/features.html), [Docker stop](https://docs.docker.com/reference/cli/docker/container/stop/), [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), [Compose specification](https://github.com/compose-spec/compose-spec/blob/main/spec.md), [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing), [extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking), [token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting), [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming), [Usage and Cost API](https://platform.claude.com/docs/en/manage-claude/usage-cost-api), [anthropic-sdk-python constants](https://github.com/anthropics/anthropic-sdk-python/blob/main/src/anthropic/_constants.py), [openai-python constants](https://github.com/openai/openai-python/blob/main/src/openai/_constants.py), [OpenAI chat completions](https://platform.openai.com/docs/api-reference/chat/create), [OpenAI reasoning guide](https://platform.openai.com/docs/guides/reasoning.md), [OpenTelemetry trace API](https://opentelemetry.io/docs/specs/otel/trace/api/), [SDK environment variables](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/sdk-environment-variables.md), [Prometheus compatibility](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/compatibility/prometheus_and_openmetrics.md), [GenAI spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md), [GenAI metrics](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md), [collector gRPC settings](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/configgrpc/README.md), [collector HTTP settings](https://github.com/open-telemetry/opentelemetry-collector/blob/main/config/confighttp/README.md), [grpc-go `MaxRecvMsgSize`](https://pkg.go.dev/google.golang.org/grpc#MaxRecvMsgSize), [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools), [Prometheus functions](https://prometheus.io/docs/prometheus/latest/querying/functions/), [Prometheus alerting rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/), [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html), [RFC 8594](https://www.rfc-editor.org/rfc/rfc8594.html), [RFC 9745](https://www.rfc-editor.org/rfc/rfc9745.html), [RFC 5280](https://www.rfc-editor.org/rfc/rfc5280), [OpenSSL x509v3_config](https://docs.openssl.org/master/man5/x509v3_config/), [cryptography x509 reference](https://cryptography.io/en/latest/x509/reference/), [Python `ssl`](https://docs.python.org/3/library/ssl.html), [ICANN `.INTERNAL` resolution](https://www.icann.org/en/board-activities-and-meetings/materials/approved-resolutions-special-meeting-of-the-icann-board-29-07-2024-en), [GitHub token formats](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github), [detect-secrets hex entropy plugin](https://github.com/Yelp/detect-secrets/blob/master/detect_secrets/plugins/high_entropy_strings.py).

Added with the later decisions: [Anthropic rate limits](https://platform.claude.com/docs/en/api/rate-limits), [PgBouncer configuration](https://www.pgbouncer.org/config.html), [Dominant Resource Fairness (NSDI 2011)](https://www.usenix.org/legacy/event/nsdi11/tech/full_papers/Ghodsi.pdf).
