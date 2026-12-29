"""FinOps Foundation FOCUS 1.1 export projection for UsageMetric records (#572, #584)."""
import csv
import io
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from zentinelle.models.usage import UsageMetric
from zentinelle.services.usage_tracking import (UsageTrackingService,
                                                canonical_provider)

FOCUS_1_1_COLUMNS = (
    'BillingAccountId',
    'ChargeCategory',
    'ProviderName',
    'ServiceName',
    'ResourceId',
    'SkuId',
    'ConsumedQuantity',
    'ConsumedUnit',
    'PricingQuantity',
    'PricingUnit',
    'EffectiveCost',
    'BilledCost',
    'ChargePeriodStart',
    'ChargePeriodEnd',
    'Tags',
)


def _to_decimal(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not dec.is_finite():
        return None
    return dec


def _resolve_metric_cost(metric: UsageMetric) -> tuple[Decimal, Decimal]:
    """Resolve (effective_cost, billed_cost) in USD for a UsageMetric row."""
    metadata = metric.metadata if isinstance(metric.metadata, dict) else {}

    effective = _to_decimal(metadata.get('effective_cost'))
    if effective is None:
        effective = _to_decimal(metadata.get('cost_usd'))

    if effective is None:
        mt = metric.metric_type
        if mt == UsageMetric.MetricType.AI_INPUT_TOKENS:
            effective = _to_decimal(metadata.get('calculated_input_cost'))
        elif mt == UsageMetric.MetricType.AI_OUTPUT_TOKENS:
            effective = _to_decimal(metadata.get('calculated_output_cost'))
        elif mt == UsageMetric.MetricType.AI_REQUESTS:
            effective = _to_decimal(metadata.get('total_estimated_cost'))

    if effective is None and metric.ai_model:
        qty = int(metric.value or 0)
        mt = metric.metric_type
        if mt == UsageMetric.MetricType.AI_INPUT_TOKENS:
            in_cost, _ = UsageTrackingService.calculate_cost(
                metric.ai_model, qty, 0, metric.ai_provider or '',
            )
            effective = in_cost
        elif mt == UsageMetric.MetricType.AI_OUTPUT_TOKENS:
            _, out_cost = UsageTrackingService.calculate_cost(
                metric.ai_model, 0, qty, metric.ai_provider or '',
            )
            effective = out_cost
        elif mt == UsageMetric.MetricType.AI_CACHE_READ_TOKENS:
            in_cost, _ = UsageTrackingService.calculate_cost(
                metric.ai_model, 0, 0, metric.ai_provider or '',
                cache_read_tokens=qty,
            )
            effective = in_cost
        elif mt == UsageMetric.MetricType.AI_CACHE_WRITE_TOKENS:
            in_cost, _ = UsageTrackingService.calculate_cost(
                metric.ai_model, 0, 0, metric.ai_provider or '',
                cache_write_tokens=qty,
            )
            effective = in_cost

    if effective is None:
        effective = _to_decimal(metadata.get('total_estimated_cost'))

    if effective is None:
        effective = Decimal('0')

    billed = _to_decimal(metadata.get('billed_cost'))
    if billed is None:
        billed = effective

    return effective, billed


def project_metric_to_focus(metric: UsageMetric) -> dict:
    """Project a single UsageMetric row into a FinOps FOCUS 1.1 record."""
    provider_name = (
        canonical_provider(metric.ai_provider)
        if metric.ai_provider
        else (metric.tool_type or 'zentinelle')
    )
    service_name = (
        'AI Inference'
        if metric.category == UsageMetric.Category.API_TOKENS
        else (metric.tool_type or metric.category or 'zentinelle')
    )
    agent_id = metric.endpoint.agent_id if (metric.endpoint_id and metric.endpoint) else ''
    resource_id = metric.resource_id or agent_id or metric.ai_request_id or str(metric.id)
    sku_id = f'{metric.ai_model}:{metric.metric_type}' if metric.ai_model else metric.metric_type

    quantity = round(float(metric.value or 0), 6)
    unit = metric.unit or 'count'
    effective_cost, billed_cost = _resolve_metric_cost(metric)
    period_iso = metric.occurred_at.isoformat() if metric.occurred_at else ''

    tags = {}
    if metric.user_identifier:
        tags['user_identifier'] = metric.user_identifier
    if agent_id:
        tags['agent_id'] = agent_id
    if metric.metric_type:
        tags['metric_type'] = metric.metric_type
    if metric.ai_request_id:
        tags['ai_request_id'] = metric.ai_request_id
    if metric.deployment_id_ext:
        tags['deployment_id'] = metric.deployment_id_ext
    if metric.region:
        tags['region'] = metric.region
    if metric.instance_type:
        tags['instance_type'] = metric.instance_type

    return {
        'BillingAccountId': str(metric.tenant_id or ''),
        'ChargeCategory': 'Usage',
        'ProviderName': provider_name,
        'ServiceName': service_name,
        'ResourceId': resource_id,
        'SkuId': sku_id,
        'ConsumedQuantity': quantity,
        'ConsumedUnit': unit,
        'PricingQuantity': quantity,
        'PricingUnit': unit,
        'EffectiveCost': round(float(effective_cost), 6),
        'BilledCost': round(float(billed_cost), 6),
        'ChargePeriodStart': period_iso,
        'ChargePeriodEnd': period_iso,
        'Tags': tags,
    }


def export_focus_rows(tenant_id: str, window_days: int = 30, limit: int = 10000) -> list[dict]:
    """Query tenant-scoped UsageMetric rows and project them into FOCUS 1.1 dicts."""
    since = timezone.now() - timedelta(days=window_days)
    qs = (
        UsageMetric.objects
        .filter(tenant_id=tenant_id, occurred_at__gte=since)
        .select_related('endpoint')
        .order_by('-occurred_at')[:limit]
    )
    return [project_metric_to_focus(metric) for metric in qs]


def render_focus_csv(rows: list[dict]) -> str:
    """Serialize FOCUS 1.1 row dicts into a RFC 4180 CSV document."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FOCUS_1_1_COLUMNS, extrasaction='ignore')
    writer.writeheader()
    for row in rows:
        csv_row = dict(row)
        tags = csv_row.get('Tags')
        if isinstance(tags, dict):
            csv_row['Tags'] = json.dumps(tags, sort_keys=True)
        writer.writerow(csv_row)
    return buf.getvalue()
