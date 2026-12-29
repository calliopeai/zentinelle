"""FinOps burn-rate forecasting, optimization insights, and ingest-volume metering (#584, #593).

Pure-Python calculation helpers live at module top-level with zero Django
dependencies so they can be verified directly without a database. Tenant-scoped
Django services lazily import models and strictly filter every query by
``tenant_id``.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal

DEFAULT_WINDOW_DAYS = 30
MIN_WINDOW_DAYS = 1
MAX_WINDOW_DAYS = 365

_BYTES_PER_GB = 1024 ** 3
_AVG_EVENT_ROW_OVERHEAD_BYTES = 256
_AVG_USAGE_ROW_OVERHEAD_BYTES = 256
_SAMPLE_LIMIT = 500

_FLAGSHIP_MODEL_RE = re.compile(
    r'(?:^|[-_/.:])(?:opus|gpt-5|o1|o3)(?:$|[-_/.:])',
    re.IGNORECASE,
)


def clamp_window_days(window_days: int) -> int:
    """Clamp requested window_days to [1, 365]."""
    return max(MIN_WINDOW_DAYS, min(int(window_days), MAX_WINDOW_DAYS))


def _safe_float(value) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if num != num or num in (float('inf'), float('-inf')):
        return 0.0
    return num


def _is_flagship_model(model_name: str) -> bool:
    if not model_name:
        return False
    return bool(_FLAGSHIP_MODEL_RE.search(str(model_name)))


def compute_burn_rate_forecast(
    daily_costs: list[dict],
    *,
    monthly_budget_usd: float | None = None,
    period_days: int = DEFAULT_WINDOW_DAYS,
) -> dict:
    """Compute FinOps burn-rate forecast from daily cost buckets.

    Each item in ``daily_costs`` is expected to contain ``cost_usd`` and
    optionally ``date`` (ISO date string) for chronological sorting.
    """
    effective_days = max(1, int(period_days))
    budget = None
    if monthly_budget_usd is not None:
        parsed_budget = _safe_float(monthly_budget_usd)
        budget = parsed_budget if parsed_budget > 0 else 0.0

    ordered = sorted(
        (daily_costs or []),
        key=lambda row: str(row.get('date', '')),
    )
    costs = [max(0.0, _safe_float(row.get('cost_usd'))) for row in ordered]

    total_spend = sum(costs)
    avg_daily_spend = total_spend / effective_days if costs else 0.0
    projected_30d_spend = avg_daily_spend * 30.0

    if len(costs) < 2:
        trend_pct = 0.0
    else:
        mid = len(costs) // 2
        first_slice = costs[:mid]
        second_slice = costs[mid:]
        first_avg = sum(first_slice) / max(1, len(first_slice))
        second_avg = sum(second_slice) / max(1, len(second_slice))
        if first_avg > 0:
            trend_pct = ((second_avg - first_avg) / first_avg) * 100.0
        elif second_avg > 0:
            trend_pct = 100.0
        else:
            trend_pct = 0.0

    days_until_budget_exhausted: float | None = None
    if budget is not None and budget > 0 and avg_daily_spend > 0:
        remaining = budget - total_spend
        if remaining <= 0:
            days_until_budget_exhausted = 0.0
        else:
            days_until_budget_exhausted = round(remaining / avg_daily_spend, 1)

    if budget is not None and budget > 0:
        utilization = projected_30d_spend / budget
        if total_spend >= budget or utilization >= 1.0:
            status = 'critical'
        elif utilization >= 0.8:
            status = 'warning'
        else:
            status = 'healthy'
    else:
        if total_spend > 0 and trend_pct >= 50.0:
            status = 'critical'
        elif total_spend > 0 and trend_pct >= 25.0:
            status = 'warning'
        else:
            status = 'healthy'

    return {
        'period_days': effective_days,
        'monthly_budget_usd': round(budget, 6) if budget is not None else None,
        'total_spend_usd': round(total_spend, 6),
        'avg_daily_spend_usd': round(avg_daily_spend, 6),
        'projected_30d_spend_usd': round(projected_30d_spend, 6),
        'trend_pct': round(trend_pct, 2),
        'days_until_budget_exhausted': days_until_budget_exhausted,
        'status': status,
    }


def compute_optimization_insights(
    model_rows: list[dict],
    *,
    high_cost_threshold_usd: float = 50.0,
) -> list[dict]:
    """Emit actionable FinOps recommendations from per-(provider, model) usage rows.

    Each row contains: ``provider``, ``model``, ``tokens``, ``cached_tokens``,
    ``cost_usd``, and ``requests``.
    """
    threshold = max(0.0, _safe_float(high_cost_threshold_usd))
    insights: list[dict] = []

    for row in (model_rows or []):
        provider = str(row.get('provider') or 'unknown')
        model = str(row.get('model') or 'unknown')
        tokens = max(0, int(_safe_float(row.get('tokens'))))
        cached_tokens = max(0, int(_safe_float(row.get('cached_tokens'))))
        cost_usd = max(0.0, _safe_float(row.get('cost_usd')))
        requests = max(0, int(_safe_float(row.get('requests'))))

        cache_ratio = cached_tokens / max(1, tokens)
        if cache_ratio < 0.15 and cost_usd >= 10.0:
            estimated_savings = round(cost_usd * 0.35, 6)
            insights.append({
                'type': 'prompt_cache_opportunity',
                'severity': 'high' if cost_usd >= threshold else 'medium',
                'provider': provider,
                'model': model,
                'title': f'Enable prompt caching for {model}',
                'recommendation': (
                    f'Cache hit ratio is {cache_ratio * 100:.1f}% across {tokens:,} tokens. '
                    'Enable provider prompt caching on repeated system prompts and tool schemas '
                    'for an estimated ~35% input cost reduction.'
                ),
                'current_cost_usd': round(cost_usd, 6),
                'estimated_savings_usd': estimated_savings,
                'metrics': {
                    'tokens': tokens,
                    'cached_tokens': cached_tokens,
                    'cache_hit_ratio': round(cache_ratio, 4),
                    'requests': requests,
                },
            })

        if _is_flagship_model(model) and cost_usd > threshold:
            estimated_savings = round(cost_usd * 0.60, 6)
            insights.append({
                'type': 'model_downgrade_candidate',
                'severity': 'high',
                'provider': provider,
                'model': model,
                'title': f'Route routine traffic off flagship model {model}',
                'recommendation': (
                    f'Spend on flagship model {model} (${cost_usd:,.2f}) exceeds the '
                    f'${threshold:,.2f} threshold. Configure soft-budget downgrade routing '
                    'to a mid-tier model for routine prompts for an estimated ~60% savings.'
                ),
                'current_cost_usd': round(cost_usd, 6),
                'estimated_savings_usd': estimated_savings,
                'metrics': {
                    'tokens': tokens,
                    'requests': requests,
                    'high_cost_threshold_usd': round(threshold, 6),
                },
            })

        if requests > 0:
            avg_tokens_per_request = tokens / requests
            if avg_tokens_per_request > 25_000:
                estimated_savings = round(cost_usd * 0.25, 6)
                insights.append({
                    'type': 'low_efficiency_volume',
                    'severity': 'medium',
                    'provider': provider,
                    'model': model,
                    'title': f'Prune oversized context windows on {model}',
                    'recommendation': (
                        f'Average payload is {avg_tokens_per_request:,.0f} tokens/request '
                        f'across {requests:,} requests. Summarize history or prune unused '
                        'tool outputs to reduce prompt bloat.'
                    ),
                    'current_cost_usd': round(cost_usd, 6),
                    'estimated_savings_usd': estimated_savings,
                    'metrics': {
                        'tokens': tokens,
                        'requests': requests,
                        'avg_tokens_per_request': round(avg_tokens_per_request, 1),
                    },
                })

    insights.sort(key=lambda item: item['estimated_savings_usd'], reverse=True)
    return insights


def compute_ingest_metering_summary(
    event_count: int,
    usage_count: int,
    approx_bytes: int,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    retention_tier: str = 'standard_30d',
) -> dict:
    """Compute commercial ingest-volume metering summary."""
    effective_days = max(1, int(window_days))
    safe_events = max(0, int(event_count))
    safe_usage = max(0, int(usage_count))
    safe_bytes = max(0, int(approx_bytes))

    total_data_points = safe_events + safe_usage
    data_points_per_day = round(total_data_points / effective_days, 2)
    gb_per_day = round((safe_bytes / _BYTES_PER_GB) / effective_days, 6)

    return {
        'window_days': effective_days,
        'retention_tier': str(retention_tier or 'standard_30d'),
        'total_data_points': total_data_points,
        'data_points_per_day': data_points_per_day,
        'estimated_bytes': safe_bytes,
        'gb_per_day': gb_per_day,
        'breakdown': {
            'events': safe_events,
            'usage_metrics': safe_usage,
        },
    }


def _resolve_tenant_monthly_budget(tenant_id: str) -> float | None:
    """Resolve aggregate tenant monthly budget from active budget_limit policies."""
    from zentinelle.models.policy import Policy

    policies = Policy.objects.filter(
        tenant_id=tenant_id,
        policy_type=Policy.PolicyType.BUDGET_LIMIT,
        enabled=True,
    )
    budgets: list[float] = []
    for policy in policies:
        cfg = policy.config if isinstance(policy.config, dict) else {}
        raw = cfg.get('monthly_budget_usd')
        if raw is None:
            raw = cfg.get('monthly_limit_usd')
        val = _safe_float(raw)
        if val > 0:
            budgets.append(val)
    if not budgets:
        return None
    return max(budgets)


def get_tenant_finops_insights(
    tenant_id: str,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict:
    """Query tenant-scoped UsageMetric records and return FinOps forecast & insights."""
    from django.utils import timezone

    from zentinelle.models.usage import UsageMetric
    from zentinelle.services.focus_export import _resolve_metric_cost
    from zentinelle.services.usage_tracking import canonical_provider

    clamped_days = clamp_window_days(window_days)
    since = timezone.now() - timedelta(days=clamped_days)

    qs = (
        UsageMetric.objects
        .filter(tenant_id=tenant_id, occurred_at__gte=since)
        .order_by('occurred_at')
    )

    daily_map: dict[str, Decimal] = {}
    model_buckets: dict[tuple[str, str], dict] = {}

    token_types = {
        UsageMetric.MetricType.AI_INPUT_TOKENS,
        UsageMetric.MetricType.AI_OUTPUT_TOKENS,
        UsageMetric.MetricType.AI_TOTAL_TOKENS,
        UsageMetric.MetricType.AI_CACHE_READ_TOKENS,
        UsageMetric.MetricType.AI_CACHE_WRITE_TOKENS,
    }
    cache_types = {
        UsageMetric.MetricType.AI_CACHE_READ_TOKENS,
        UsageMetric.MetricType.AI_CACHE_WRITE_TOKENS,
    }

    for metric in qs.iterator(chunk_size=1000):
        effective_cost, _ = _resolve_metric_cost(metric)
        day_key = metric.occurred_at.date().isoformat() if metric.occurred_at else ''
        if day_key:
            daily_map[day_key] = daily_map.get(day_key, Decimal('0')) + effective_cost

        if metric.category == UsageMetric.Category.API_TOKENS or metric.ai_model:
            provider = (
                canonical_provider(metric.ai_provider)
                if metric.ai_provider
                else 'unknown'
            )
            model = metric.ai_model or 'unknown'
            bucket_key = (provider, model)
            bucket = model_buckets.get(bucket_key)
            if bucket is None:
                bucket = {
                    'provider': provider,
                    'model': model,
                    'tokens': 0,
                    'cached_tokens': 0,
                    'cost_usd': Decimal('0'),
                    'explicit_requests': 0,
                    'request_ids': set(),
                }
                model_buckets[bucket_key] = bucket

            bucket['cost_usd'] += effective_cost
            qty = max(0, int(metric.value or 0))
            if metric.metric_type in token_types:
                bucket['tokens'] += qty
            if metric.metric_type in cache_types:
                bucket['cached_tokens'] += qty
            if metric.metric_type == UsageMetric.MetricType.AI_REQUESTS:
                bucket['explicit_requests'] += qty
            if metric.ai_request_id:
                bucket['request_ids'].add(metric.ai_request_id)

    daily_costs = [
        {'date': day, 'cost_usd': round(float(cost), 6)}
        for day, cost in sorted(daily_map.items())
    ]

    model_rows = []
    for bucket in model_buckets.values():
        requests = bucket['explicit_requests'] or len(bucket['request_ids'])
        model_rows.append({
            'provider': bucket['provider'],
            'model': bucket['model'],
            'tokens': bucket['tokens'],
            'cached_tokens': bucket['cached_tokens'],
            'cost_usd': round(float(bucket['cost_usd']), 6),
            'requests': requests,
        })
    model_rows.sort(key=lambda row: row['cost_usd'], reverse=True)

    monthly_budget_usd = _resolve_tenant_monthly_budget(tenant_id)
    forecast = compute_burn_rate_forecast(
        daily_costs,
        monthly_budget_usd=monthly_budget_usd,
        period_days=clamped_days,
    )
    insights = compute_optimization_insights(model_rows)

    return {
        'tenant_id': str(tenant_id),
        'window_days': clamped_days,
        'burn_rate_forecast': forecast,
        'optimization_insights': insights,
        'total_estimated_savings_usd': round(
            sum(item['estimated_savings_usd'] for item in insights), 6,
        ),
        'daily_costs': daily_costs,
        'model_breakdown': model_rows,
    }


def _estimate_json_field_bytes(qs, field_name: str, total_count: int, overhead_bytes: int) -> int:
    if total_count <= 0:
        return 0
    sample = list(qs.values_list(field_name, flat=True)[:_SAMPLE_LIMIT])
    if not sample:
        return total_count * overhead_bytes
    sample_bytes = 0
    for item in sample:
        if item:
            sample_bytes += len(json.dumps(item, default=str).encode('utf-8'))
        sample_bytes += overhead_bytes
    avg_row_bytes = sample_bytes / len(sample)
    return int(round(avg_row_bytes * total_count))


def _resolve_retention_tier(tenant_id: str) -> str:
    from django.db.models import Max

    from zentinelle.models.retention_policy import RetentionPolicy

    max_days = (
        RetentionPolicy.objects
        .filter(tenant_id=tenant_id, enabled=True)
        .aggregate(max_days=Max('retention_days'))
        .get('max_days')
    )
    if max_days is None or max_days <= 30:
        return 'standard_30d'
    if max_days <= 90:
        return 'extended_90d'
    if max_days <= 365:
        return 'compliance_365d'
    return 'archive_multi_year'


def get_tenant_ingest_metering(
    tenant_id: str,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict:
    """Query tenant-scoped Event and UsageMetric volumes for commercial metering."""
    from django.utils import timezone

    from zentinelle.models.event import Event
    from zentinelle.models.usage import UsageMetric

    clamped_days = clamp_window_days(window_days)
    since = timezone.now() - timedelta(days=clamped_days)

    event_qs = Event.objects.filter(tenant_id=tenant_id, occurred_at__gte=since)
    usage_qs = UsageMetric.objects.filter(tenant_id=tenant_id, occurred_at__gte=since)

    event_count = event_qs.count()
    usage_count = usage_qs.count()

    event_bytes = _estimate_json_field_bytes(
        event_qs, 'payload', event_count, _AVG_EVENT_ROW_OVERHEAD_BYTES,
    )
    usage_bytes = _estimate_json_field_bytes(
        usage_qs, 'metadata', usage_count, _AVG_USAGE_ROW_OVERHEAD_BYTES,
    )
    retention_tier = _resolve_retention_tier(tenant_id)

    summary = compute_ingest_metering_summary(
        event_count,
        usage_count,
        event_bytes + usage_bytes,
        window_days=clamped_days,
        retention_tier=retention_tier,
    )
    summary['tenant_id'] = str(tenant_id)
    return summary
