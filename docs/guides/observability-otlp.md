# Observability, OTLP Traces & SIEM Export

Zentinelle unifies AI agent telemetry, distributed tracing, runaway loop detection, SIEM audit streaming, and Prometheus operational metrics under tenant-scoped, fail-closed authentication.

## OTLP/HTTP JSON Trace Ingestion

Agents and OpenTelemetry SDKs can send standard OTLP/HTTP JSON `ExportTraceServiceRequest` payloads directly to:

```http
POST /api/zentinelle/v1/otlp/v1/traces
```

- **Authentication**: `X-Zentinelle-Key: sk_agent_...` (the API key owns tenant and agent identity; OTLP resource attributes never override tenant or agent authority).
- **Validation**:
  - Up to `1000` spans per request.
  - `traceId` must be a nonzero 32-character hex string; `spanId` must be a nonzero 16-character hex string.
  - Span timestamps must be valid Unix nanoseconds.
- **Response**: Returns HTTP `200` with `{}` (the standard OTLP `ExportTraceServiceResponse`).

Example:

```bash
curl -fsS -X POST "https://zen.example.com/api/zentinelle/v1/otlp/v1/traces" \
  -H "X-Zentinelle-Key: $AGENT_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "resourceSpans": [{
      "resource": {
        "attributes": [{"key": "service.name", "value": {"stringValue": "code-agent"}}]
      },
      "scopeSpans": [{
        "spans": [{
          "traceId": "4bf92f3577b34da6a3ce929d0e0e4736",
          "spanId": "00f067aa0ba902b7",
          "name": "llm.chat",
          "startTimeUnixNano": "1767040000000000000",
          "endTimeUnixNano": "1767040001200000000",
          "attributes": [
            {"key": "gen_ai.system", "value": {"stringValue": "anthropic"}},
            {"key": "gen_ai.request.model", "value": {"stringValue": "claude-sonnet-4-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1240"}},
            {"key": "openinference.span.kind", "value": {"stringValue": "LLM"}}
          ]
        }]
      }]
    }]
  }'
```

### Metadata-Mode GenAI & OpenInference Preservation

When a tenant runs with `CONTENT_CAPTURE_MODE=metadata` (the default in production), Zentinelle strips arbitrary prompt/completion content while preserving safe structural telemetry attributes (`backend/zentinelle/services/otlp.py`):

- **GenAI semantic conventions**: `gen_ai.system`, `gen_ai.provider`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.operation.name`, `gen_ai.usage.*`, `gen_ai.conversation.id`
- **OpenInference & LLM conventions**: `openinference.span.kind`, `llm.model_name`, `llm.provider`, `llm.token_count.*`
- **Agent, tool & transport metadata**: `tool.name`, `tool.status`, `session.id`, `service.name`, `service.version`, `agent.*`, `task.*`, `error.type`, `http.request.method`, `http.response.status_code`

All other attributes are placed under the content-capture envelope so the tenant's retention and redaction policy governs them.

## Global Traces Waterfall Explorer

Ingested OTLP spans are queryable through the Trace Tree API and rendered in the portal's Global Traces Waterfall Explorer at `/traces`:

- `GET /api/zentinelle/v1/traces` — List recent traces for the tenant (supports `window_hours` up to 90 days and `limit` up to 200).
- `GET /api/zentinelle/v1/traces/<trace_id>` — Retrieve the reconstructed parent/child span waterfall for a single trace, including model attribution (`gen_ai.request.model`, `gen_ai.response.model`, `llm.model_name`) and session correlation.

## Runaway Agent Loop Detection

Deterministically inspect a sequence of agent tool calls for thrashing or runaway loops without invoking an LLM judge:

```http
POST /api/zentinelle/v1/observability/loop-check
```

- **Authentication**: Agent API key (`X-Zentinelle-Key`), platform service key, or portal session.
- **Signals evaluated** (`backend/zentinelle/services/loop_detector.py`):

| Signal | Parameter | Default | Description |
|---|---|---|---|
| `identical_repeat` | `max_repeats` | `4` | Repeated identical `(tool, args)` SHA-256 signatures |
| `error_streak` | `max_error_streak` | `3` | Consecutive errored tool calls (`status: "error"` or truthy `error`) |
| `ping_pong_cycle` | `max_ping_pong_cycles` | `3` | Alternating `A -> B -> A -> B` tool call cycles |
| `velocity_burst` | `max_calls_per_minute` | `30` | Tool call rate spike within any 60-second sliding window |

Example request:

```bash
curl -fsS -X POST "https://zen.example.com/api/zentinelle/v1/observability/loop-check" \
  -H "X-Zentinelle-Key: $AGENT_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "max_repeats": 4,
    "tool_calls": [
      {"tool": "read_file", "args": {"path": "config.yaml"}, "status": "ok"},
      {"tool": "read_file", "args": {"path": "config.yaml"}, "status": "ok"},
      {"tool": "read_file", "args": {"path": "config.yaml"}, "status": "ok"},
      {"tool": "read_file", "args": {"path": "config.yaml"}, "status": "ok"}
    ]
  }'
```

The response returns `is_loop` (boolean), `recommended_action` (`"none"`, `"warn"`, or `"stop"`), `signals`, and `total_calls`.

## SIEM Export (CEF & NDJSON)

Stream tenant governance, alert, and telemetry events to Splunk, Sentinel, Datadog, or Chronicle:

```http
GET /api/zentinelle/v1/observability/export/siem?format=ndjson|cef&window_hours=24&limit=1000
```

- **Authentication**: Portal session (viewer role or higher) or platform service key (`Authorization: Bearer sk_service_...`).
- **Parameters**:
  - `format`: `ndjson` (default) or `cef` (Common Event Format with strict delimiter and newline escaping to prevent SIEM log injection).
  - `window_hours`: clamped to `1`–`720` (default `24`).
  - `limit`: clamped to `1`–`5000` (default `1000`).

Example CEF pull:

```bash
curl -fsS -H "Authorization: Bearer $SERVICE_KEY" \
  "https://zen.example.com/api/zentinelle/v1/observability/export/siem?format=cef&window_hours=24&limit=1000"
```

## Prometheus Metrics

Zentinelle exposes Prometheus 0.0.4 text exposition on both the control plane and the Go gateway.

### Control Plane (`GET /api/zentinelle/v1/metrics`)

Secure by default. Scrapers must authenticate using one of:

1. Static scrape token: `Authorization: Bearer <ZENTINELLE_METRICS_TOKEN>` (global scope).
2. Platform service key: `Authorization: Bearer sk_service_...` (global scope).
3. Portal session (tenant-scoped).

Unauthenticated scraping is disabled unless `ZENTINELLE_METRICS_PUBLIC=true` is explicitly configured.

Key metrics exposed:

- `zentinelle_up`
- `zentinelle_agent_endpoints_total`
- `zentinelle_policies_total`
- `zentinelle_events_24h_total`
- `zentinelle_usage_cost_usd_24h`
- `zentinelle_usage_tokens_24h_total`
- `zentinelle_approvals_pending_total`

### Go Runtime Gateway (`GET /metrics`)

Exposed on the gateway port (`8742` by default) for in-cluster Prometheus scraping with bounded label cardinality (capped at 2,000 label sets with an `overflow` bucket):

- `zentinelle_gateway_requests_total`
- `zentinelle_gateway_policy_denied_total`
- `zentinelle_gateway_upstream_errors_total`
- `zentinelle_gateway_policy_check_errors_total`
- `zentinelle_gateway_request_duration_seconds`
- `zentinelle_gateway_policy_check_duration_seconds`
- `zentinelle_gateway_upstream_duration_seconds`
- `zentinelle_gateway_active_connections`

## Related Guides

- [Kubernetes Helm Deployment](../install/kubernetes-helm.md) — Configuring Prometheus Operator `ServiceMonitor`
- [Agent Host Protocol](../agent-host.md) — AHP hooks and OTLP session correlation
- [Active FinOps & Token Metering](finops.md) — Disjoint token accounting and FOCUS 1.1 export
