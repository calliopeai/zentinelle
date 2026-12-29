"""Live AI Bill of Materials (AI-BOM) — CycloneDX 1.6 JSON builder.

Assembles a tenant-scoped CycloneDX 1.6 BOM capturing:
  - Registered AI agent endpoints (`AgentEndpoint`)
  - Observed LLM models and providers (`UsageMetric` within `window_days`)
  - Active governance policies (`Policy`)
"""
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from typing import Any, Dict, Iterable, List

CYCLONEDX_BOM_FORMAT = 'CycloneDX'
CYCLONEDX_SPEC_VERSION = '1.6'
MIN_WINDOW_DAYS = 1
MAX_WINDOW_DAYS = 365
DEFAULT_WINDOW_DAYS = 30


def clamp_window_days(window_days: int = DEFAULT_WINDOW_DAYS) -> int:
    """Clamp window_days to [1, 365]."""
    return max(MIN_WINDOW_DAYS, min(int(window_days), MAX_WINDOW_DAYS))


def _get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _deterministic_serial_number(tenant_id: str) -> str:
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'zentinelle:aibom:{tenant_id}')}"


def _extract_agent_sbom_field(ep: Any, key: str) -> str:
    """Look up optional OCI SBOM metadata across metadata, config, or top-level keys."""
    for source in (_get(ep, 'metadata', None), _get(ep, 'config', None)):
        if isinstance(source, dict):
            val = source.get(key)
            if val:
                return str(val).strip()
    top = _get(ep, key, None)
    return str(top).strip() if top else ''


def format_cyclonedx_bom(
    tenant_id: str,
    agents: Iterable[Any],
    models: Iterable[Any],
    policies: Iterable[Any],
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> Dict[str, Any]:
    """Build a pure CycloneDX 1.6 JSON document from pre-fetched fleet records.

    Accepts dicts or model-like objects so callers and unit tests can validate
    CycloneDX 1.6 schema compliance without requiring a Django database.
    """
    clamped_window = clamp_window_days(window_days)
    fleet_ref = f"tenant:{tenant_id}"
    timestamp = datetime.now(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    components: List[Dict[str, Any]] = []
    agent_count = 0
    model_count = 0
    policy_count = 0

    for ep in agents:
        agent_id = str(_get(ep, 'agent_id', ''))
        name = str(_get(ep, 'name', '') or agent_id)
        metadata = _get(ep, 'metadata', None)
        version = _get(ep, 'version', None)
        if not version and isinstance(metadata, dict):
            version = metadata.get('version')
        version_str = str(version) if version else 'unknown'
        agent_type = str(_get(ep, 'agent_type', 'custom') or 'custom')
        ep_status = str(_get(ep, 'status', 'unknown') or 'unknown')
        health = str(_get(ep, 'health', 'unknown') or 'unknown')
        capabilities = _get(ep, 'capabilities', None) or []
        if isinstance(capabilities, (list, tuple, set)):
            capabilities_str = ','.join(str(c) for c in capabilities)
        else:
            capabilities_str = str(capabilities)

        agent_properties = [
            {'name': 'zentinelle:kind', 'value': 'agent_endpoint'},
            {'name': 'zentinelle:agent_type', 'value': agent_type},
            {'name': 'zentinelle:status', 'value': ep_status},
            {'name': 'zentinelle:health', 'value': health},
            {'name': 'zentinelle:capabilities', 'value': capabilities_str},
        ]
        image_digest = _extract_agent_sbom_field(ep, 'image_digest')
        if image_digest:
            agent_properties.append({'name': 'zentinelle:image_digest', 'value': image_digest})

        agent_component: Dict[str, Any] = {
            'type': 'application',
            'bom-ref': f'agent:{agent_id}',
            'name': name,
            'version': version_str,
            'properties': agent_properties,
        }

        sbom_artifact_ref = _extract_agent_sbom_field(ep, 'sbom_artifact_ref')
        if sbom_artifact_ref:
            sbom_format = _extract_agent_sbom_field(ep, 'sbom_format')
            comment = f'OCI SBOM ({sbom_format})' if sbom_format else 'OCI SBOM'
            agent_component['externalReferences'] = [
                {
                    'type': 'bom',
                    'url': sbom_artifact_ref,
                    'comment': comment,
                }
            ]

        components.append(agent_component)
        agent_count += 1

    for m in models:
        provider = str(_get(m, 'provider', '') or 'unknown')
        model_name = str(_get(m, 'model', '') or '')
        tokens_window = int(_get(m, 'tokens_window', 0) or 0)
        cost_usd_window = float(_get(m, 'cost_usd_window', 0.0) or 0.0)
        request_count_window = int(_get(m, 'request_count_window', 0) or 0)

        components.append({
            'type': 'machine-learning-model',
            'bom-ref': f'model:{provider}:{model_name}',
            'name': model_name,
            'supplier': {'name': provider},
            'properties': [
                {'name': 'zentinelle:kind', 'value': 'llm_model'},
                {'name': 'zentinelle:provider', 'value': provider},
                {'name': 'zentinelle:tokens_window', 'value': str(tokens_window)},
                {'name': 'zentinelle:cost_usd_window', 'value': f'{cost_usd_window:.6f}'},
                {'name': 'zentinelle:request_count_window', 'value': str(request_count_window)},
            ],
        })
        model_count += 1

    for pol in policies:
        policy_id = str(_get(pol, 'id', ''))
        name = str(_get(pol, 'name', '') or policy_id)
        policy_type = str(_get(pol, 'policy_type', '') or '')
        enforcement = str(_get(pol, 'enforcement', '') or '')
        scope_type = str(_get(pol, 'scope_type', '') or '')

        components.append({
            'type': 'service',
            'bom-ref': f'policy:{policy_id}',
            'name': name,
            'properties': [
                {'name': 'zentinelle:kind', 'value': 'governance_policy'},
                {'name': 'zentinelle:policy_type', 'value': policy_type},
                {'name': 'zentinelle:enforcement', 'value': enforcement},
                {'name': 'zentinelle:scope_type', 'value': scope_type},
            ],
        })
        policy_count += 1

    dependencies = [
        {
            'ref': fleet_ref,
            'dependsOn': [comp['bom-ref'] for comp in components],
        }
    ]

    return {
        'bomFormat': CYCLONEDX_BOM_FORMAT,
        'specVersion': CYCLONEDX_SPEC_VERSION,
        'serialNumber': _deterministic_serial_number(tenant_id),
        'version': 1,
        'metadata': {
            'timestamp': timestamp,
            'tools': {
                'components': [
                    {
                        'type': 'application',
                        'bom-ref': 'tool:zentinelle-ai',
                        'name': 'Zentinelle AI',
                        'publisher': 'Calliope AI',
                        'version': '1.0.0',
                    }
                ]
            },
            'component': {
                'type': 'application',
                'bom-ref': fleet_ref,
                'name': f'zentinelle-ai-fleet-{tenant_id}',
                'description': f'Live AI fleet inventory for tenant {tenant_id}',
            },
            'properties': [
                {'name': 'zentinelle:total_agents', 'value': str(agent_count)},
                {'name': 'zentinelle:total_models', 'value': str(model_count)},
                {'name': 'zentinelle:total_policies', 'value': str(policy_count)},
                {'name': 'zentinelle:window_days', 'value': str(clamped_window)},
            ],
        },
        'components': components,
        'dependencies': dependencies,
    }


def _extract_cost_from_metadata(meta: Any) -> float:
    if not isinstance(meta, dict):
        return 0.0
    for key in ('total_estimated_cost', 'cost_usd', 'estimated_cost_usd'):
        val = meta.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def build_cyclonedx_ai_bom(tenant_id: str, window_days: int = DEFAULT_WINDOW_DAYS) -> Dict[str, Any]:
    """Query tenant-scoped fleet inventory and return a CycloneDX 1.6 AI-BOM dict."""
    from django.db.models import Sum
    from django.utils import timezone

    from zentinelle.models import AgentEndpoint, Policy, UsageMetric

    clamped_window = clamp_window_days(window_days)
    since = timezone.now() - timedelta(days=clamped_window)

    agents = list(
        AgentEndpoint.objects.filter(tenant_id=tenant_id).order_by('agent_id')
    )

    usage_qs = (
        UsageMetric.objects.filter(
            tenant_id=tenant_id,
            occurred_at__gte=since,
        )
        .exclude(ai_model='')
    )

    # Aggregate token and request metrics per (provider, model)
    model_metrics: Dict[tuple, Dict[str, Any]] = defaultdict(
        lambda: {
            'input_tokens': 0,
            'output_tokens': 0,
            'cache_read_tokens': 0,
            'cache_write_tokens': 0,
            'total_tokens_fallback': 0,
            'request_count': 0,
            'cost_usd': 0.0,
        }
    )

    grouped = (
        usage_qs.values('ai_provider', 'ai_model', 'metric_type')
        .annotate(total=Sum('value'))
    )
    for row in grouped:
        provider = row['ai_provider'] or 'unknown'
        model_name = row['ai_model']
        mtype = row['metric_type']
        total_val = int(row['total'] or 0)
        bucket = model_metrics[(provider, model_name)]
        if mtype == UsageMetric.MetricType.AI_INPUT_TOKENS:
            bucket['input_tokens'] += total_val
        elif mtype == UsageMetric.MetricType.AI_OUTPUT_TOKENS:
            bucket['output_tokens'] += total_val
        elif mtype == UsageMetric.MetricType.AI_CACHE_READ_TOKENS:
            bucket['cache_read_tokens'] += total_val
        elif mtype == UsageMetric.MetricType.AI_CACHE_WRITE_TOKENS:
            bucket['cache_write_tokens'] += total_val
        elif mtype == UsageMetric.MetricType.AI_TOTAL_TOKENS:
            bucket['total_tokens_fallback'] += total_val
        elif mtype == UsageMetric.MetricType.AI_REQUESTS:
            bucket['request_count'] += total_val

    for provider, model_name, meta in (
        usage_qs.filter(metric_type=UsageMetric.MetricType.AI_REQUESTS)
        .values_list('ai_provider', 'ai_model', 'metadata')
        .iterator(chunk_size=500)
    ):
        key = (provider or 'unknown', model_name)
        model_metrics[key]['cost_usd'] += _extract_cost_from_metadata(meta)

    models_list = []
    for (provider, model_name) in sorted(model_metrics.keys()):
        bucket = model_metrics[(provider, model_name)]
        granular_tokens = (
            bucket['input_tokens']
            + bucket['output_tokens']
            + bucket['cache_read_tokens']
            + bucket['cache_write_tokens']
        )
        tokens_window = granular_tokens if granular_tokens > 0 else bucket['total_tokens_fallback']
        models_list.append({
            'provider': provider,
            'model': model_name,
            'tokens_window': tokens_window,
            'cost_usd_window': round(bucket['cost_usd'], 6),
            'request_count_window': bucket['request_count'],
        })

    policies = list(
        Policy.objects.filter(
            tenant_id=tenant_id,
            enabled=True,
        )
        .exclude(enforcement=Policy.Enforcement.DISABLED)
        .order_by('name', 'id')
    )

    return format_cyclonedx_bom(
        tenant_id=tenant_id,
        agents=agents,
        models=models_list,
        policies=policies,
        window_days=clamped_window,
    )
