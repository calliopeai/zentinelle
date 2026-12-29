# Active FinOps & Token Metering

Zentinelle provides an end-to-end FinOps layer across the control plane and Go runtime gateway: canonical prompt-cache token accounting, per-model cache-tier pricing, budget-aware model downgrade routing, automatic Anthropic prompt-cache injection, multi-provider failover, and [FinOps Foundation FOCUS 1.1](https://focus.finops.org/) cost export.

## Canonical FinOps Ledger

Token usage is recorded in `UsageMetric` using disjoint component types so dashboards, alerts, Prometheus metrics, and exports never double-count `ai_total_tokens`:

| Metric Type | Meaning |
|---|---|
| `ai_input_tokens` | Non-cached prompt/input tokens |
| `ai_output_tokens` | Completion/output tokens |
| `ai_cache_read_tokens` | Prompt tokens served from provider prompt cache |
| `ai_cache_write_tokens` | Prompt tokens written to provider prompt cache |

### Prompt-Cache Token Normalization

Provider usage payloads use different schemas for cached tokens. Zentinelle normalizes them in `backend/zentinelle/services/provider_usage.py` before writing to the ledger:

- **Anthropic**: `cache_read_input_tokens` → `cache_read_tokens`; `cache_creation_input_tokens` → `cache_write_tokens`; total prompt = `input_tokens + cache_write + cache_read`.
- **OpenAI / OpenAI-compatible**: `prompt_tokens_details.cached_tokens` (or `input_tokens_details.cached_tokens`) → `cache_read_tokens`; uncached `input_tokens = max(0, prompt - cache_read - cache_write)`.
- **AWS Bedrock**: `cacheReadInputTokens` → `cache_read_tokens`; `cacheWriteInputTokens` → `cache_write_tokens`.
- **Google Gemini / Vertex**: `cachedContentTokenCount` (or `cached_content_token_count`) → `cache_read_tokens`.

### Per-Model Cache-Tier Pricing

All cost calculations flow through a single resolver (`resolve_model_pricing` and `price_tokens` in `backend/zentinelle/services/usage_tracking.py`):

1. **Authoritative registry + shipped catalog**: Exact model IDs are resolved from the tenant's `AIModel` registry first, falling back to the shipped catalog (`services/model_prices.py`). There is no fuzzy matching — unpriced models report unknown cost rather than `$0`.
2. **Long-context tiers**: When total input (`input_tokens + cache_read_tokens + cache_write_tokens`) exceeds a model's `long_context.above_input_tokens` threshold, the request is priced at the long-context tier rate in full.
3. **Cache-tier pricing**: Explicit per-model `cache_read` and `cache_write` rates are used when published. Otherwise, standard provider multipliers are applied to the base input rate:

| Provider | Default Cache Read Multiplier | Default Cache Write Multiplier |
|---|---|---|
| `anthropic`, `bedrock` | `0.10x` | `1.25x` |
| `openai`, `openrouter` | `0.50x` | `1.00x` |
| `google` | `0.25x` | `1.00x` |

## Active Gateway Controls

The Go runtime gateway enforces active cost controls on the request path without requiring changes to agent code.

### Budget-Aware Model Downgrade Routing

When a `budget_limit` policy evaluates a request approaching its budget threshold and returns `downgrade_model` (either top-level or inside `effective_config` / `context`), the gateway rewrites the JSON `"model"` field before forwarding upstream and adds a response header so callers and telemetry can observe the rewrite:

```http
X-Zentinelle-Model-Downgraded: gpt-4o->gpt-4o-mini
```

If the request already targets the downgraded model or is non-JSON, the body is left unchanged.

### Automatic Anthropic Prompt-Cache Injection

Enable automatic ephemeral cache breakpoint injection for Anthropic `/v1/messages` traffic:

```bash
export AUTO_PROMPT_CACHE=true
export AUTO_PROMPT_CACHE_MIN_CHARS=4096   # default: 4096 characters
```

When enabled, the gateway inspects JSON bodies routed to Anthropic (or paths containing `/messages`) and injects `"cache_control": {"type": "ephemeral"}` onto:

- Large `system` prompts (string or text-block array) whose total text length is at least `AUTO_PROMPT_CACHE_MIN_CHARS`, unless a `cache_control` block is already present.
- Large `tools` arrays whose serialized JSON length is at least `AUTO_PROMPT_CACHE_MIN_CHARS`, placed on the last tool definition.

When at least one breakpoint is injected, the gateway sets:

```http
X-Zentinelle-Prompt-Cache-Injected: true
```

### Multi-Provider Failover

Configure automatic single-hop failover on transient upstream failures (`429`, `502`, `503`, `504`, and `529` Overloaded) using `FAILOVER_PROVIDERS` as either JSON or comma-separated `src=dst1|dst2` entries:

```bash
# JSON format
export FAILOVER_PROVIDERS='{"openai":["mistral","deepseek"],"anthropic":["bedrock"]}'

# Equivalent CSV format
export FAILOVER_PROVIDERS='openai=mistral|deepseek,anthropic=bedrock'
```

Behavior:

- The gateway resolves the fallback provider's stored credential via the same tenant key lookup used for primary requests, skipping any candidate without a configured key.
- At most **one** failover hop is attempted per request to prevent retry loops.
- Successful failovers emit a response header identifying the route transition:

```http
X-Zentinelle-Failover: openai->mistral
```

## FOCUS 1.1 Cost Export

Export tenant usage in [FinOps Foundation FOCUS 1.1](https://focus.finops.org/) format via:

```http
GET /api/zentinelle/v1/finops/focus?format=csv|json&window_days=30
```

- **Authentication**: Portal session (viewer role or higher) or platform service key (`Authorization: Bearer sk_service_...`).
- **Parameters**:
  - `format`: `json` (default) or `csv` (returns `Content-Disposition: attachment; filename="focus_1_1_export.csv"`).
  - `window_days`: integer from `1` to `365` (default `30`).
- **Columns** (15 standard FOCUS 1.1 fields): `BillingAccountId`, `ChargeCategory`, `ProviderName`, `ServiceName`, `ResourceId`, `SkuId`, `ConsumedQuantity`, `ConsumedUnit`, `PricingQuantity`, `PricingUnit`, `EffectiveCost`, `BilledCost`, `ChargePeriodStart`, `ChargePeriodEnd`, `Tags`.

Example CSV export:

```bash
curl -fsS -H "Authorization: Bearer $SERVICE_KEY" \
  "https://zen.example.com/api/zentinelle/v1/finops/focus?format=csv&window_days=30" \
  -o focus_1_1_export.csv
```

## Showback, Burn-Rate Insights & Metering

- **Budget Showback & Anomaly Reconciliation**: Query committed vs. actual reconciled spend grouped by `endpoint`, `team`, `app`, `session`, or `task`:

  ```bash
  curl -fsS -b cookies.txt \
    "https://zen.example.com/api/zentinelle/v1/budgets/showback?group_by=team"
  ```

- **Burn-Rate Insights (`GET /api/zentinelle/v1/finops/insights`)**: Surfaces tenant spend velocity, projected period burn-rate, cache-hit savings, and anomaly indicators for FinOps dashboards (`/usage`, `/usage/budgets`, `/usage/anomalies`).
- **Billing Metering (`GET /api/zentinelle/v1/finops/metering`)**: Aggregates canonical token and request counts per tenant, model, and provider for downstream chargeback and SaaS billing pipelines.

## Related Guides

- [Observability, OTLP & SIEM](observability-otlp.md) — Prometheus cost/token gauges and trace correlation
- [Agent Effectiveness & Functional Assertions](agent-effectiveness.md) — Cost-per-completed-task and `max_cost_usd` contracts
- [Dependable Controls](../dependable-controls.md) — Policy enforcement, tenancy, and budget admission guarantees
