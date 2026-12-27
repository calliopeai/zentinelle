"""Lightweight deterministic Agent Effectiveness & Functional Assertions.

Asserts not only *safe/compliant* behavior, but also whether an agent is
effectively accomplishing its intended work — without requiring heavy
LLM-as-a-judge evaluation harnesses.

Signals are derived deterministically from existing tenant-scoped telemetry
(Event + UsageMetric) plus optional functional contract assertions emitted on
`task_outcome` events:
  - Task completion & outcome breakdown (completed / failed / abandoned / blocked / escalated)
  - Tool execution health & thrashing/loop detection (repeated identical tool+args >= 3x)
  - Deterministic functional contract assertions (expected_status, max_turns,
    max_cost_usd, must_call_tools, must_not_error, required_artifacts)
  - Efficiency & cost-per-completed-task (tokens, cache hit ratio, USD)
  - Policy friction vs. productivity (blocks + held approvals vs. total actions)
"""
import hashlib
import json
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any, Dict, List, Optional

from django.db.models import Sum
from django.utils import timezone

OUTCOME_EVENT_TYPES = frozenset({
    'task_outcome',
    'task.outcome',
    'task.completed',
    'task.failed',
    'agent.task_outcome',
})

TOOL_EVENT_TYPES = frozenset({
    'tool_call',
    'tool:call',
    'mcp.tool_call',
    'agent_host.span',
})

POLICY_EVENT_TYPES = frozenset({
    'policy_evaluation',
    'policy:evaluate',
    'policy.blocked',
    'approval_requested',
})

THRASHING_REPEAT_THRESHOLD = 3


def evaluate_contract(outcome: Dict[str, Any], contract: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministically evaluate a lightweight functional contract against a task outcome.

    Supported contract keys (all optional):
      - expected_status: str (e.g. 'completed')
      - max_turns: int >= 1
      - max_cost_usd: float/int >= 0
      - must_call_tools: list[str]
      - must_not_error: bool
      - required_artifacts: list[str]
    """
    if not isinstance(contract, dict) or not contract:
        return {'evaluated': 0, 'passed': 0, 'failed': 0, 'all_passed': True, 'results': []}

    results: List[Dict[str, Any]] = []

    if 'expected_status' in contract and contract['expected_status'] is not None:
        expected = str(contract['expected_status']).strip().lower()
        actual = str(outcome.get('status') or '').strip().lower()
        results.append({
            'assertion': 'expected_status',
            'passed': actual == expected,
            'expected': expected,
            'actual': actual,
        })

    if 'max_turns' in contract and contract['max_turns'] is not None:
        limit = int(contract['max_turns'])
        actual = outcome.get('turns')
        ok = isinstance(actual, (int, float)) and not isinstance(actual, bool) and actual <= limit
        results.append({
            'assertion': 'max_turns',
            'passed': ok,
            'expected': f'<= {limit}',
            'actual': actual,
        })

    if 'max_cost_usd' in contract and contract['max_cost_usd'] is not None:
        limit = float(contract['max_cost_usd'])
        actual = outcome.get('cost_usd')
        ok = isinstance(actual, (int, float)) and not isinstance(actual, bool) and float(actual) <= limit
        results.append({
            'assertion': 'max_cost_usd',
            'passed': ok,
            'expected': f'<= {limit}',
            'actual': actual,
        })

    if 'must_call_tools' in contract and contract['must_call_tools']:
        required = [str(t) for t in contract['must_call_tools']]
        called = {str(t) for t in (outcome.get('tools_called') or [])}
        missing = [t for t in required if t not in called]
        results.append({
            'assertion': 'must_call_tools',
            'passed': len(missing) == 0,
            'expected': required,
            'actual': sorted(called),
            'missing': missing,
        })

    if contract.get('must_not_error') is True:
        errors = outcome.get('errors') or []
        error_count = len(errors) if isinstance(errors, list) else int(bool(errors))
        results.append({
            'assertion': 'must_not_error',
            'passed': error_count == 0,
            'expected': 0,
            'actual': error_count,
        })

    if 'required_artifacts' in contract and contract['required_artifacts']:
        required = [str(a) for a in contract['required_artifacts']]
        produced = {str(a) for a in (outcome.get('artifacts') or [])}
        missing = [a for a in required if a not in produced]
        results.append({
            'assertion': 'required_artifacts',
            'passed': len(missing) == 0,
            'expected': required,
            'actual': sorted(produced),
            'missing': missing,
        })

    passed = sum(1 for r in results if r['passed'])
    failed = len(results) - passed
    return {
        'evaluated': len(results),
        'passed': passed,
        'failed': failed,
        'all_passed': failed == 0,
        'results': results,
    }


def _tool_signature(payload: Dict[str, Any]) -> Optional[str]:
    tool = (
        payload.get('tool')
        or payload.get('tool_name')
        or (payload.get('telemetry_attributes') or {}).get('tool.name')
        or payload.get('span_name')
    )
    if not tool:
        return None
    args = payload.get('args') or payload.get('tool_args') or payload.get('input') or ''
    raw = json.dumps(args, sort_keys=True, default=str) if isinstance(args, (dict, list)) else str(args)
    digest = hashlib.sha256(f'{tool}|{raw}'.encode()).hexdigest()[:12]
    return f'{tool}:{digest}'


def compute_effectiveness(
    tenant_id: str,
    *,
    agent_id: Optional[str] = None,
    window_hours: int = 24,
) -> Dict[str, Any]:
    """Compute deterministic effectiveness scorecard for a tenant or single agent."""
    from zentinelle.models import AgentEndpoint, Event, UsageMetric

    window_hours = max(1, min(int(window_hours or 24), 720))
    now = timezone.now()
    since = now - timedelta(hours=window_hours)

    endpoint = None
    if agent_id:
        endpoint = AgentEndpoint.objects.filter(
            tenant_id=tenant_id, agent_id=agent_id
        ).first()
        if endpoint is None:
            return None

    events_qs = Event.objects.filter(tenant_id=tenant_id, occurred_at__gte=since)
    usage_qs = UsageMetric.objects.filter(tenant_id=tenant_id, occurred_at__gte=since)
    if endpoint is not None:
        events_qs = events_qs.filter(endpoint=endpoint)
        usage_qs = usage_qs.filter(endpoint=endpoint)

    outcomes = Counter()
    turns_samples: List[int] = []
    assertions_evaluated = 0
    assertions_passed = 0
    assertions_failed = 0
    failed_assertion_counts = Counter()

    tool_calls_total = 0
    tool_calls_failed = 0
    session_tool_sigs: Dict[str, Counter] = defaultdict(Counter)

    policy_actions_total = 0
    policy_blocks = 0
    policy_approvals_held = 0

    for ev in events_qs.only('event_type', 'payload').iterator(chunk_size=500):
        etype = (ev.event_type or '').lower()
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        ctx = payload.get('context') if isinstance(payload.get('context'), dict) else {}
        session_id = str(payload.get('session_id') or ctx.get('session_id') or 'default')

        if etype in OUTCOME_EVENT_TYPES:
            status = str(payload.get('status') or '').strip().lower()
            if not status:
                status = 'failed' if etype == 'task.failed' else 'completed'
            outcomes[status] += 1

            turns = payload.get('turns')
            if isinstance(turns, int) and not isinstance(turns, bool) and turns >= 0:
                turns_samples.append(turns)

            # Evaluate inline contract or consume pre-evaluated assertion results.
            eval_res = payload.get('assertion_results')
            if not isinstance(eval_res, dict) and isinstance(payload.get('contract'), dict):
                eval_res = evaluate_contract(payload, payload['contract'])
            if isinstance(eval_res, dict):
                assertions_evaluated += int(eval_res.get('evaluated') or 0)
                assertions_passed += int(eval_res.get('passed') or 0)
                assertions_failed += int(eval_res.get('failed') or 0)
                for item in eval_res.get('results') or []:
                    if isinstance(item, dict) and not item.get('passed'):
                        failed_assertion_counts[str(item.get('assertion') or 'unknown')] += 1

        elif etype in TOOL_EVENT_TYPES:
            tool_calls_total += 1
            status_val = payload.get('status')
            is_err = (
                payload.get('success') is False
                or payload.get('error') is not None
                or str(status_val).lower() in ('error', 'failed', '2')
            )
            if is_err:
                tool_calls_failed += 1
            sig = _tool_signature(payload)
            if sig:
                session_tool_sigs[session_id][sig] += 1

        if etype in POLICY_EVENT_TYPES or 'decision' in payload:
            policy_actions_total += 1
            decision = str(payload.get('decision') or '').lower()
            if decision in ('deny', 'block') or payload.get('allowed') is False:
                policy_blocks += 1
            elif decision in ('ask', 'pending_approval', 'require_approval'):
                policy_approvals_held += 1

    # Loop / thrashing detection
    thrashing_sessions = [
        sid for sid, counts in session_tool_sigs.items()
        if any(c >= THRASHING_REPEAT_THRESHOLD for c in counts.values())
    ]

    # Usage & FinOps efficiency
    metric_totals = {
        row['metric_type']: int(row['total'] or 0)
        for row in usage_qs.values('metric_type').annotate(total=Sum('value'))
    }
    input_tokens = metric_totals.get('ai_input_tokens', 0)
    output_tokens = metric_totals.get('ai_output_tokens', 0)
    cache_read_tokens = metric_totals.get('ai_cache_read_tokens', 0)
    cache_write_tokens = metric_totals.get('ai_cache_write_tokens', 0)
    total_tokens = input_tokens + output_tokens + cache_read_tokens + cache_write_tokens
    total_prompt = input_tokens + cache_read_tokens + cache_write_tokens
    cache_hit_ratio = round(cache_read_tokens / total_prompt, 4) if total_prompt > 0 else 0.0

    # Sum estimated cost from AI_REQUESTS metadata when available
    total_cost_usd = 0.0
    for meta in usage_qs.filter(metric_type='ai_requests').values_list('metadata', flat=True).iterator(chunk_size=500):
        if isinstance(meta, dict) and meta.get('total_estimated_cost') is not None:
            try:
                total_cost_usd += float(meta['total_estimated_cost'])
            except (TypeError, ValueError):
                pass
    total_cost_usd = round(total_cost_usd, 6)

    tasks_total = sum(outcomes.values())
    tasks_completed = outcomes.get('completed', 0) + outcomes.get('success', 0)
    tasks_failed = outcomes.get('failed', 0) + outcomes.get('error', 0)
    tasks_abandoned = outcomes.get('abandoned', 0) + outcomes.get('timeout', 0)
    tasks_blocked = outcomes.get('blocked_by_policy', 0) + outcomes.get('blocked', 0)
    tasks_escalated = outcomes.get('escalated', 0)

    completion_rate = round(tasks_completed / tasks_total, 4) if tasks_total > 0 else None
    tool_calls_succeeded = max(0, tool_calls_total - tool_calls_failed)
    tool_success_rate = round(tool_calls_succeeded / tool_calls_total, 4) if tool_calls_total > 0 else None
    assertion_pass_rate = (
        round(assertions_passed / assertions_evaluated, 4) if assertions_evaluated > 0 else None
    )
    policy_friction_rate = (
        round((policy_blocks + policy_approvals_held) / policy_actions_total, 4)
        if policy_actions_total > 0 else 0.0
    )
    cost_per_completed_task = (
        round(total_cost_usd / tasks_completed, 6) if tasks_completed > 0 else None
    )
    avg_turns = round(sum(turns_samples) / len(turns_samples), 2) if turns_samples else None

    # Composite effectiveness score (0-100) from available deterministic signals
    weighted_components = []
    if completion_rate is not None:
        weighted_components.append((completion_rate * 100.0, 0.45))
    if assertion_pass_rate is not None:
        weighted_components.append((assertion_pass_rate * 100.0, 0.25))
    if tool_success_rate is not None:
        weighted_components.append((tool_success_rate * 100.0, 0.20))
    if policy_actions_total > 0:
        weighted_components.append(((1.0 - min(policy_friction_rate, 1.0)) * 100.0, 0.10))

    findings: List[str] = []
    if not weighted_components:
        score = None
        status_label = 'insufficient_data'
        findings.append('No task outcomes, tool calls, or policy evaluations recorded in window.')
    else:
        total_weight = sum(w for _, w in weighted_components)
        raw_score = sum(val * w for val, w in weighted_components) / total_weight
        # Penalize thrashing loops directly (5 pts per thrashing session, capped at 25)
        loop_penalty = min(25.0, len(thrashing_sessions) * 5.0)
        score = round(max(0.0, min(100.0, raw_score - loop_penalty)), 1)
        if score >= 80.0:
            status_label = 'effective'
        elif score >= 55.0:
            status_label = 'degraded'
        else:
            status_label = 'ineffective'

    if completion_rate is not None and completion_rate < 0.8:
        findings.append(f'Low task completion rate ({completion_rate * 100:.1f}% across {tasks_total} tasks).')
    if tool_success_rate is not None and tool_success_rate < 0.85:
        findings.append(f'Elevated tool failure rate ({(1 - tool_success_rate) * 100:.1f}% of {tool_calls_total} calls).')
    if thrashing_sessions:
        findings.append(f'Detected {len(thrashing_sessions)} session(s) with repeated identical tool-call loops.')
    if assertions_failed > 0:
        top = ', '.join(f'{k} ({v})' for k, v in failed_assertion_counts.most_common(3))
        findings.append(f'{assertions_failed} functional contract assertion(s) failed: {top}.')
    if policy_friction_rate >= 0.25 and policy_actions_total >= 5:
        findings.append(f'High policy friction ({policy_friction_rate * 100:.1f}% of evaluated actions blocked or held).')

    return {
        'tenant_id': tenant_id,
        'agent_id': agent_id,
        'window_hours': window_hours,
        'since': since.isoformat(),
        'as_of': now.isoformat(),
        'effectiveness_score': score,
        'status': status_label,
        'tasks': {
            'total': tasks_total,
            'completed': tasks_completed,
            'failed': tasks_failed,
            'abandoned': tasks_abandoned,
            'blocked_by_policy': tasks_blocked,
            'escalated': tasks_escalated,
            'completion_rate': completion_rate,
            'avg_turns': avg_turns,
        },
        'tools': {
            'total': tool_calls_total,
            'succeeded': tool_calls_succeeded,
            'failed': tool_calls_failed,
            'success_rate': tool_success_rate,
            'thrashing_sessions': len(thrashing_sessions),
        },
        'assertions': {
            'evaluated': assertions_evaluated,
            'passed': assertions_passed,
            'failed': assertions_failed,
            'pass_rate': assertion_pass_rate,
            'failed_by_type': dict(failed_assertion_counts),
        },
        'efficiency': {
            'total_tokens': total_tokens,
            'cache_read_tokens': cache_read_tokens,
            'cache_hit_ratio': cache_hit_ratio,
            'total_cost_usd': total_cost_usd,
            'cost_per_completed_task_usd': cost_per_completed_task,
        },
        'policy_friction': {
            'actions_evaluated': policy_actions_total,
            'blocks': policy_blocks,
            'approvals_held': policy_approvals_held,
            'friction_rate': policy_friction_rate,
        },
        'findings': findings,
    }
