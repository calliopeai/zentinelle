"""Retained Session Evidence & OpenInference Harness Correlation (#500).

Provides:
- ``assemble_session_evidence``: Pure-Python, deterministic evidence assembler
  correlating OpenInference/OTLP spans, tool calls, policy decisions, approval
  holds, ``task_outcome`` assertions, and usage metrics into a signed/hashed
  ``zentinelle.session.evidence.v1`` bundle (zero Django DB required).
- ``list_tenant_sessions``: Tenant-scoped summary list of recent sessions.
- ``get_tenant_session_evidence``: Tenant-scoped full evidence bundle lookup.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA_VERSION = 'zentinelle.session.evidence.v1'

_MAX_SCAN_EVENTS = 10000

_MODEL_ATTR_KEYS = (
    'gen_ai.request.model',
    'gen_ai.response.model',
    'llm.model_name',
)

_HARNESS_ALIASES = {
    'claude': ('claude-code', 'claude_code', 'claudecode', 'claude'),
    'codex': ('openai-codex', 'codex-cli', 'codex_cli', 'codex'),
    'langgraph': ('langgraph', 'langchain', 'langsmith'),
    'strands': ('strands-agents', 'aws-strands', 'strands_agents', 'strands'),
    'agterm': ('agterm', 'antigravity', 'agy'),
    'factory': ('factory-ai', 'factory_ai', 'factory', 'droid'),
}


def _to_iso(value: Any) -> str:
    """Normalize a datetime or ISO timestamp string into an ISO-8601 UTC string."""
    if value is None or value == '':
        return ''
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ''
        try:
            parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
            dt = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            return text
    return str(value)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _match_harness(candidate: Any) -> str | None:
    if not isinstance(candidate, str):
        return None
    norm = candidate.strip().lower()
    if not norm:
        return None
    for canonical, aliases in _HARNESS_ALIASES.items():
        for alias in aliases:
            if norm == alias or alias in norm:
                return canonical
    return None


def _extract_telemetry_attrs(payload: dict) -> dict:
    attrs = payload.get('telemetry_attributes')
    return attrs if isinstance(attrs, dict) else {}


def _extract_context(payload: dict) -> dict:
    ctx = payload.get('context')
    return ctx if isinstance(ctx, dict) else {}


def extract_session_id(payload: Any, correlation_id: str = '') -> str:
    """Extract session_id from an event payload or correlation_id."""
    if isinstance(payload, dict):
        ctx = _extract_context(payload)
        if ctx.get('session_id'):
            return str(ctx['session_id']).strip()
        if payload.get('session_id'):
            return str(payload['session_id']).strip()
        attrs = _extract_telemetry_attrs(payload)
        for key in ('session.id', 'gen_ai.conversation.id', 'vscode.agent_host.session.uri'):
            if attrs.get(key):
                return str(attrs[key]).strip()
    if correlation_id:
        return str(correlation_id).strip()
    return ''


def _detect_harness(events: list[dict], usage_rows: list[dict]) -> str:
    """Detect the agent harness from telemetry attributes, payloads, and usage."""
    explicit_candidates: list[str] = []
    secondary_candidates: list[str] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        payload = event.get('payload') if isinstance(event.get('payload'), dict) else {}
        ctx = _extract_context(payload)
        attrs = _extract_telemetry_attrs(payload)

        for val in (
            payload.get('harness'),
            payload.get('agent_harness'),
            ctx.get('harness'),
            ctx.get('agent_harness'),
            attrs.get('agent.harness'),
            attrs.get('agent.framework'),
            attrs.get('openinference.harness'),
            attrs.get('harness'),
        ):
            if isinstance(val, str) and val.strip():
                explicit_candidates.append(val.strip())

        for val in (
            attrs.get('service.name'),
            attrs.get('agent.name'),
            ctx.get('service_name'),
            payload.get('span_name'),
            event.get('agent_id'),
        ):
            if isinstance(val, str) and val.strip():
                secondary_candidates.append(val.strip())

    for row in usage_rows:
        if not isinstance(row, dict):
            continue
        meta = row.get('metadata') if isinstance(row.get('metadata'), dict) else {}
        for val in (meta.get('harness'), meta.get('agent_harness')):
            if isinstance(val, str) and val.strip():
                explicit_candidates.append(val.strip())
        for val in (row.get('tool_type'), meta.get('service_name'), row.get('agent_id')):
            if isinstance(val, str) and val.strip():
                secondary_candidates.append(val.strip())

    for candidate in explicit_candidates:
        matched = _match_harness(candidate)
        if matched:
            return matched
    if explicit_candidates:
        return explicit_candidates[0].lower()

    for candidate in secondary_candidates:
        matched = _match_harness(candidate)
        if matched:
            return matched

    return 'unknown'


def _classify_policy_decision(event_type: str, payload: dict) -> tuple[str | None, str]:
    """Return (bucket, raw_decision) where bucket is 'allowed'|'denied'|'ask'|None."""
    result = payload.get('result') if isinstance(payload.get('result'), dict) else {}
    enforcement = payload.get('enforcement') if isinstance(payload.get('enforcement'), dict) else {}

    raw_decision = (
        result.get('decision')
        or payload.get('decision')
        or enforcement.get('action')
        or ''
    )
    decision_norm = str(raw_decision).strip().lower()
    approval_id = str(payload.get('approval_request_id') or '').strip()
    et_lower = event_type.lower()

    if decision_norm in ('ask', 'hold', 'pending_approval', 'require_approval'):
        return 'ask', 'ask'
    if approval_id and (et_lower.startswith('policy_') or 'approval' in et_lower):
        return 'ask', decision_norm or 'ask'

    if et_lower == 'policy_violation' or decision_norm in ('deny', 'denied', 'block', 'blocked'):
        return 'denied', decision_norm or 'deny'
    if 'allowed' in result and result['allowed'] is False:
        return 'denied', decision_norm or 'deny'

    if decision_norm in ('allow', 'allowed', 'permit', 'alert'):
        return 'allowed', decision_norm
    if et_lower.startswith('policy_evaluation') or ('allowed' in result and result['allowed'] is True):
        return 'allowed', decision_norm or 'allow'

    return None, decision_norm


def _extract_event_models(payload: dict, attrs: dict) -> list[str]:
    models: list[str] = []
    for key in _MODEL_ATTR_KEYS:
        val = attrs.get(key)
        if val:
            models.append(str(val).strip())
    ctx = _extract_context(payload)
    for val in (payload.get('model'), payload.get('ai_model'), ctx.get('model')):
        if val:
            models.append(str(val).strip())
    return [m for m in models if m]


def _extract_event_tools(event_type: str, payload: dict, attrs: dict) -> list[str]:
    tools: list[str] = []
    ctx = _extract_context(payload)
    for val in (
        attrs.get('tool.name'),
        payload.get('tool_name'),
        payload.get('tool'),
        ctx.get('tool_name'),
        ctx.get('tool'),
    ):
        if isinstance(val, str) and val.strip():
            tools.append(val.strip())

    tools_called = payload.get('tools_called')
    if isinstance(tools_called, list):
        for item in tools_called:
            if isinstance(item, str) and item.strip():
                tools.append(item.strip())

    oi_kind = str(attrs.get('openinference.span.kind') or '').strip().upper()
    if oi_kind == 'TOOL' and not tools:
        span_name = payload.get('span_name')
        if isinstance(span_name, str) and span_name.strip():
            tools.append(span_name.strip())

    return tools


def _extract_span_tokens(attrs: dict, payload: dict) -> int:
    total = _to_int(attrs.get('llm.token_count.total') or attrs.get('gen_ai.usage.total_tokens'))
    if total is not None and total > 0:
        return total
    inp = _to_int(
        attrs.get('gen_ai.usage.input_tokens')
        or attrs.get('llm.token_count.prompt')
        or payload.get('input_tokens')
    ) or 0
    out = _to_int(
        attrs.get('gen_ai.usage.output_tokens')
        or attrs.get('llm.token_count.completion')
        or payload.get('output_tokens')
    ) or 0
    return max(0, inp + out)


def _compute_digest(canonical_body: dict) -> str:
    encoded = json.dumps(
        canonical_body,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
    ).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def assemble_session_evidence(
    tenant_id: str,
    session_id: str,
    events: list[dict],
    usage_rows: list[dict],
) -> dict:
    """Assemble a deterministic retained session evidence bundle (pure Python).

    Correlates OpenInference/OTLP spans, tool calls, policy decisions,
    approval holds, ``task_outcome`` assertions, and usage rows into a single
    chronological timeline with a SHA-256 ``evidence_digest``.
    """
    events_list = list(events or [])
    usage_list = list(usage_rows or [])

    trace_ids: set[str] = set()
    agent_ids: set[str] = set()
    models_used: set[str] = set()
    tools_invoked: set[str] = set()
    policy_decisions = {'allowed': 0, 'denied': 0, 'ask': 0}

    timeline: list[dict] = []
    timestamps: list[str] = []

    latest_outcome: tuple[str, str] | None = None
    span_tokens_total = 0
    event_cost_total = 0.0

    for event in events_list:
        if not isinstance(event, dict):
            continue
        payload = event.get('payload') if isinstance(event.get('payload'), dict) else {}
        attrs = _extract_telemetry_attrs(payload)
        ctx = _extract_context(payload)

        event_type = str(event.get('event_type') or event.get('type') or '').strip()
        et_lower = event_type.lower()
        occurred_at = _to_iso(event.get('occurred_at') or event.get('timestamp'))
        if occurred_at:
            timestamps.append(occurred_at)

        event_id = str(event.get('id') or event.get('event_id') or '').strip()
        agent_id = str(
            event.get('agent_id')
            or payload.get('agent_id')
            or ctx.get('agent_id')
            or ''
        ).strip()
        if agent_id:
            agent_ids.add(agent_id)

        trace_id = str(payload.get('trace_id') or attrs.get('trace_id') or '').strip()
        if trace_id:
            trace_ids.add(trace_id)

        span_id = str(payload.get('span_id') or '').strip()
        parent_span_id = str(payload.get('parent_span_id') or '').strip()
        span_name = str(
            payload.get('span_name')
            or (payload.get('content', {}).get('name') if isinstance(payload.get('content'), dict) else '')
            or ''
        ).strip()
        oi_kind = str(
            attrs.get('openinference.span.kind')
            or payload.get('openinference.span.kind')
            or ''
        ).strip()

        ev_models = _extract_event_models(payload, attrs)
        models_used.update(ev_models)

        ev_tools = _extract_event_tools(event_type, payload, attrs)
        tools_invoked.update(ev_tools)

        bucket, raw_decision = _classify_policy_decision(event_type, payload)
        if bucket:
            policy_decisions[bucket] += 1

        approval_request_id = str(payload.get('approval_request_id') or '').strip()

        # Classify timeline entry kind
        if et_lower == 'task_outcome':
            kind = 'task_outcome'
        elif approval_request_id or 'approval' in et_lower:
            kind = 'approval_hold'
        elif bucket is not None:
            kind = 'policy_decision'
        elif et_lower in ('tool_call', 'tool.call'):
            kind = 'tool_call'
        elif et_lower == 'agent_host.span' or span_id or oi_kind:
            kind = 'span'
        else:
            kind = 'event'

        entry: dict[str, Any] = {
            'occurred_at': occurred_at,
            'kind': kind,
            'event_type': event_type,
        }
        if event_id:
            entry['event_id'] = event_id
        if agent_id:
            entry['agent_id'] = agent_id
        if trace_id:
            entry['trace_id'] = trace_id
        if span_id:
            entry['span_id'] = span_id
        if parent_span_id:
            entry['parent_span_id'] = parent_span_id
        if span_name:
            entry['span_name'] = span_name
        if oi_kind:
            entry['openinference_span_kind'] = oi_kind
        if ev_models:
            entry['model'] = ev_models[0]
        if ev_tools:
            entry['tool_name'] = ev_tools[0]
        if raw_decision:
            entry['decision'] = raw_decision
        result_obj = payload.get('result') if isinstance(payload.get('result'), dict) else {}
        reason = str(result_obj.get('reason') or payload.get('reason') or '').strip()
        if reason:
            entry['reason'] = reason
        if approval_request_id:
            entry['approval_request_id'] = approval_request_id

        duration_ms = _to_float(payload.get('duration_ms'))
        if duration_ms is not None and kind == 'span':
            entry['duration_ms'] = round(max(0.0, duration_ms), 2)

        if kind == 'span' and 'status' in payload:
            entry['status'] = payload['status']
        elif kind == 'task_outcome':
            outcome_status = str(payload.get('status') or '').strip().lower()
            if outcome_status:
                entry['status'] = outcome_status
                if latest_outcome is None or occurred_at >= latest_outcome[0]:
                    latest_outcome = (occurred_at, outcome_status)
            assertions = payload.get('assertion_results')
            if isinstance(assertions, dict) and 'all_passed' in assertions:
                entry['assertions_passed'] = bool(assertions['all_passed'])

        span_tokens_total += _extract_span_tokens(attrs, payload)

        ev_cost = _to_float(
            payload.get('cost_usd')
            if payload.get('cost_usd') is not None
            else attrs.get('gen_ai.usage.cost_usd')
        )
        if ev_cost is not None and ev_cost > 0:
            event_cost_total += ev_cost

        timeline.append(entry)

    # Sort timeline deterministically in chronological order
    timeline.sort(
        key=lambda item: (
            item.get('occurred_at') or '',
            item.get('kind') or '',
            item.get('event_type') or '',
            item.get('trace_id') or '',
            item.get('span_id') or '',
            item.get('event_id') or '',
        )
    )

    # Aggregate usage rows
    usage_total_tokens = 0
    usage_io_tokens = 0
    usage_cost_total = 0.0

    for row in usage_list:
        if not isinstance(row, dict):
            continue
        meta = row.get('metadata') if isinstance(row.get('metadata'), dict) else {}
        occurred_at = _to_iso(row.get('occurred_at'))
        if occurred_at:
            timestamps.append(occurred_at)

        agent_id = str(row.get('agent_id') or meta.get('agent_id') or '').strip()
        if agent_id:
            agent_ids.add(agent_id)

        trace_id = str(row.get('trace_id') or meta.get('trace_id') or '').strip()
        if trace_id:
            trace_ids.add(trace_id)

        for val in (row.get('ai_model'), row.get('model'), meta.get('model')):
            if isinstance(val, str) and val.strip():
                models_used.add(val.strip())

        metric_type = str(row.get('metric_type') or '').strip().lower()
        val_int = _to_int(row.get('value'))
        if val_int is not None and val_int > 0:
            if metric_type == 'ai_total_tokens':
                usage_total_tokens += val_int
            elif metric_type in ('ai_input_tokens', 'ai_output_tokens'):
                usage_io_tokens += val_int

        row_cost = _to_float(
            row.get('cost_usd')
            if row.get('cost_usd') is not None
            else (
                meta.get('cost_usd')
                if meta.get('cost_usd') is not None
                else meta.get('estimated_cost_usd')
            )
        )
        if row_cost is not None and row_cost > 0:
            usage_cost_total += row_cost

    if usage_total_tokens > 0:
        total_tokens = usage_total_tokens
    elif usage_io_tokens > 0:
        total_tokens = usage_io_tokens
    else:
        total_tokens = span_tokens_total

    total_cost_usd = round(
        usage_cost_total if usage_cost_total > 0 else event_cost_total,
        6,
    )

    started_at = min(timestamps) if timestamps else None
    ended_at = max(timestamps) if timestamps else None
    harness = _detect_harness(events_list, usage_list)

    body = {
        'schema': SCHEMA_VERSION,
        'tenant_id': str(tenant_id),
        'session_id': str(session_id),
        'harness': harness,
        'trace_ids': sorted(trace_ids),
        'agent_ids': sorted(agent_ids),
        'models_used': sorted(models_used),
        'tools_invoked': sorted(tools_invoked),
        'policy_decisions': policy_decisions,
        'total_tokens': int(total_tokens),
        'total_cost_usd': total_cost_usd,
        'outcome': latest_outcome[1] if latest_outcome is not None else None,
        'started_at': started_at,
        'ended_at': ended_at,
        'event_count': len(timeline),
        'usage_count': len(usage_list),
        'timeline': timeline,
    }
    body['evidence_digest'] = _compute_digest(body)
    return body


def _serialize_event_row(event) -> dict:
    agent_id = ''
    if getattr(event, 'endpoint_id', None) and getattr(event, 'endpoint', None) is not None:
        agent_id = event.endpoint.agent_id
    return {
        'id': str(event.id),
        'event_type': event.event_type,
        'event_category': event.event_category,
        'occurred_at': event.occurred_at,
        'agent_id': agent_id,
        'user_identifier': event.user_identifier,
        'correlation_id': event.correlation_id,
        'payload': event.payload if isinstance(event.payload, dict) else {},
    }


def _serialize_usage_row(row) -> dict:
    agent_id = ''
    if getattr(row, 'endpoint_id', None) and getattr(row, 'endpoint', None) is not None:
        agent_id = row.endpoint.agent_id
    return {
        'id': str(row.id),
        'metric_type': row.metric_type,
        'value': row.value,
        'unit': row.unit,
        'ai_provider': row.ai_provider,
        'ai_model': row.ai_model,
        'ai_request_id': row.ai_request_id,
        'agent_id': agent_id,
        'tool_type': row.tool_type,
        'resource_id': row.resource_id,
        'occurred_at': row.occurred_at,
        'metadata': row.metadata if isinstance(row.metadata, dict) else {},
    }


def list_tenant_sessions(
    tenant_id: str,
    *,
    window_days: int = 30,
    limit: int = 50,
) -> list[dict]:
    """Aggregate recent tenant events carrying a session ID into summaries."""
    from django.utils import timezone as dj_timezone

    from zentinelle.models import Event

    since = dj_timezone.now() - timedelta(days=window_days)
    qs = (
        Event.objects.filter(
            tenant_id=tenant_id,
            occurred_at__gte=since,
        )
        .select_related('endpoint')
        .order_by('-occurred_at')
    )

    grouped: dict[str, list[dict]] = {}
    for event in qs[:_MAX_SCAN_EVENTS]:
        payload = event.payload if isinstance(event.payload, dict) else {}
        session_id = extract_session_id(payload, event.correlation_id)
        if not session_id:
            continue
        grouped.setdefault(session_id, []).append(_serialize_event_row(event))

    summaries: list[dict] = []
    for session_id, session_events in grouped.items():
        assembled = assemble_session_evidence(tenant_id, session_id, session_events, [])
        summaries.append({
            'session_id': session_id,
            'harness': assembled['harness'],
            'agent_ids': assembled['agent_ids'],
            'trace_count': len(assembled['trace_ids']),
            'event_count': assembled['event_count'],
            'models_used': assembled['models_used'],
            'policy_decisions': assembled['policy_decisions'],
            'outcome': assembled['outcome'],
            'started_at': assembled['started_at'],
            'ended_at': assembled['ended_at'],
        })

    summaries.sort(key=lambda s: s['ended_at'] or '', reverse=True)
    return summaries[:limit]


def get_tenant_session_evidence(tenant_id: str, session_id: str) -> dict | None:
    """Query all tenant Event and UsageMetric rows for session_id and assemble evidence."""
    from django.db.models import Q

    from zentinelle.models import Event, UsageMetric

    events = list(
        Event.objects.filter(tenant_id=tenant_id)
        .filter(
            Q(payload__context__session_id=session_id)
            | Q(payload__session_id=session_id)
            | Q(correlation_id=session_id)
        )
        .select_related('endpoint')
        .order_by('occurred_at')
    )

    usage_rows = list(
        UsageMetric.objects.filter(tenant_id=tenant_id)
        .filter(
            Q(metadata__session_id=session_id)
            | Q(metadata__context__session_id=session_id)
            | Q(resource_id=session_id)
        )
        .select_related('endpoint')
        .order_by('occurred_at')
    )

    if not events and not usage_rows:
        return None

    return assemble_session_evidence(
        tenant_id=tenant_id,
        session_id=session_id,
        events=[_serialize_event_row(e) for e in events],
        usage_rows=[_serialize_usage_row(u) for u in usage_rows],
    )
