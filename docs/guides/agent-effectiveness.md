# Agent Effectiveness & Functional Assertions

Safety and compliance policies tell you whether an agent stayed within guardrails; **Agent Effectiveness** tells you whether the agent actually accomplished its intended work — deterministically, without slow or costly LLM-as-a-judge harnesses.

Zentinelle computes effectiveness scorecards directly from tenant-scoped telemetry (`Event` + `UsageMetric`) and optional functional contract assertions submitted on task completion (`backend/zentinelle/services/effectiveness.py`).

## What Effectiveness Measures

- **Task completion & outcome breakdown**: `completed`, `failed`, `abandoned`, `blocked`, and `escalated` rates across `task_outcome` events.
- **Deterministic functional contract assertions**: Pass/fail verification against explicit per-task contracts.
- **Tool execution health & thrashing**: Flags repeated identical `(tool, args)` calls (`>= 3` repeats).
- **Efficiency & cost per completed task**: Total tokens, prompt-cache hit ratio, and USD cost per completed task.
- **Policy friction vs. productivity**: Policy blocks and held human approvals relative to total agent actions.

## API Endpoints & Portal Views

| Surface | Path | Auth |
|---|---|---|
| Submit outcome & evaluate contract | `POST /api/zentinelle/v1/effectiveness/assert` | Agent API key (`X-Zentinelle-Key`) |
| Fleet effectiveness scorecard | `GET /api/zentinelle/v1/effectiveness?window_hours=24` | Portal session or service key |
| Per-agent effectiveness scorecard | `GET /api/zentinelle/v1/agent/<agent_id>/effectiveness?window_hours=24` | Portal session or service key |
| Portal agent effectiveness view | `/agents/[agentId]/effectiveness` | Portal session |

## Deterministic Functional Contract Assertions

When an agent finishes a task, call `POST /api/zentinelle/v1/effectiveness/assert` with the observed outcome and an optional `contract` object. All six contract keys are optional and evaluated deterministically:

| Contract Key | Type | Pass Condition |
|---|---|---|
| `expected_status` | `string` | Lowercased `status` equals `expected_status` (e.g. `"completed"`) |
| `max_turns` | `int >= 1` | Numeric `turns <= max_turns` |
| `max_cost_usd` | `float >= 0` | Numeric `cost_usd <= max_cost_usd` |
| `must_call_tools` | `list[str]` | Every listed tool name appears in `tools_called` |
| `must_not_error` | `bool` | When `true`, `errors` list is empty (`len(errors) == 0`) |
| `required_artifacts` | `list[str]` | Every listed artifact name/path appears in `artifacts` |

### Example Request

```bash
curl -fsS -X POST "https://zen.example.com/api/zentinelle/v1/effectiveness/assert" \
  -H "X-Zentinelle-Key: $AGENT_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "pr-review-1042",
    "session_id": "sess-9a8b7c",
    "status": "completed",
    "turns": 6,
    "cost_usd": 0.18,
    "tools_called": ["search_docs", "run_tests", "write_report"],
    "errors": [],
    "artifacts": ["summary.md"],
    "contract": {
      "expected_status": "completed",
      "max_turns": 10,
      "max_cost_usd": 0.50,
      "must_call_tools": ["search_docs", "write_report"],
      "must_not_error": true,
      "required_artifacts": ["summary.md"]
    }
  }'
```

### Example Response (`201 Created`)

```json
{
  "event_id": "b7c4f2a1-...",
  "agent_id": "docs-worker-01",
  "status": "completed",
  "passed": true,
  "assertions": {
    "evaluated": 6,
    "passed": 6,
    "failed": 0,
    "all_passed": true,
    "results": [
      {"assertion": "expected_status", "passed": true, "expected": "completed", "actual": "completed"},
      {"assertion": "max_turns", "passed": true, "expected": "<= 10", "actual": 6},
      {"assertion": "max_cost_usd", "passed": true, "expected": "<= 0.5", "actual": 0.18},
      {"assertion": "must_call_tools", "passed": true, "expected": ["search_docs", "write_report"], "actual": ["run_tests", "search_docs", "write_report"], "missing": []},
      {"assertion": "must_not_error", "passed": true, "expected": 0, "actual": 0},
      {"assertion": "required_artifacts", "passed": true, "expected": ["summary.md"], "actual": ["summary.md"], "missing": []}
    ]
  }
}
```

Each submission is stored as a `task_outcome` telemetry `Event` (correlated by `task_id` or `session_id`) so fleet and per-agent scorecards update immediately.

## Querying Scorecards

```bash
# Fleet-wide effectiveness over the last 24 hours
curl -fsS -H "Authorization: Bearer $SERVICE_KEY" \
  "https://zen.example.com/api/zentinelle/v1/effectiveness?window_hours=24"

# Single agent scorecard over the last 7 days
curl -fsS -H "Authorization: Bearer $SERVICE_KEY" \
  "https://zen.example.com/api/zentinelle/v1/agent/docs-worker-01/effectiveness?window_hours=168"
```

## SDK, Factory & AGTerm Integration

- **Python / TypeScript SDKs**: Emit a `task_outcome` assertion at the end of a workflow or agent run by posting the collected turn count, tool list, artifacts, and estimated cost to `/api/zentinelle/v1/effectiveness/assert` with the agent's `X-Zentinelle-Key`.
- **Factory & CI pipelines**: Gate agent prompt or model rollouts on `passed == true` from `/api/zentinelle/v1/effectiveness/assert` (for example, asserting `max_cost_usd` and `required_artifacts` across golden tasks before promoting a canary route).
- **AGTerm / coding agent sessions**: Pair Agent Host Protocol (`PreToolUse`/`PostToolUse`) hooks with an end-of-session `effectiveness/assert` hook to correlate tool-call telemetry, OTLP traces, and task outcomes under the same `session_id`.

## Related Guides

- [Active FinOps & Token Metering](finops.md) — Cost calculation and budget downgrade controls
- [Observability, OTLP & SIEM](observability-otlp.md) — Trace waterfalls and runaway loop detection
- [Agent Host Protocol](../agent-host.md) — Session hooks and event correlation
