"""
Prometheus text exposition endpoint for Zentinelle operational metrics.

GET /api/zentinelle/v1/metrics

Security model (secure by default):
- Authenticated via any of:
  1. Static scrape bearer token (`ZENTINELLE_METRICS_TOKEN` env var via
     `Authorization: Bearer <token>`), global scope.
  2. Platform service key (`Authorization: Bearer sk_service_...`), global scope.
  3. Portal session authentication (`PORTAL_AUTH`), tenant-scoped.
- Unauthenticated scraping is ONLY allowed when `ZENTINELLE_METRICS_PUBLIC=true`
  is explicitly set in the environment.
"""
import hmac
import logging
import os
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import authentication, exceptions
from rest_framework.permissions import BasePermission
from rest_framework.views import APIView

from zentinelle.api.auth import (ZentinelleServiceKeyAuthentication,
                                 ZentinelleServiceUser)
from zentinelle.api.permissions import PORTAL_AUTH
from zentinelle.api.views.prometheus_format import (PROMETHEUS_CONTENT_TYPE,
                                                    render_prometheus_metrics)
from zentinelle.auth.roles import can_view
from zentinelle.models import (AgentEndpoint, ApprovalRequest, Event, Policy,
                               UsageMetric)
from zentinelle.schema.auth_helpers import get_request_tenant_id
from zentinelle.utils.api_keys import KeyPrefixes

logger = logging.getLogger(__name__)

# Sum disjoint token components (avoid double-counting ai_total_tokens).
TOKEN_METRIC_TYPES = (
    UsageMetric.MetricType.AI_INPUT_TOKENS,
    UsageMetric.MetricType.AI_OUTPUT_TOKENS,
    UsageMetric.MetricType.AI_CACHE_READ_TOKENS,
    UsageMetric.MetricType.AI_CACHE_WRITE_TOKENS,
)


def _is_metrics_public() -> bool:
    return os.environ.get('ZENTINELLE_METRICS_PUBLIC', '').strip().lower() in (
        '1',
        'true',
        'yes',
    )


def _configured_metrics_token() -> str:
    return os.environ.get('ZENTINELLE_METRICS_TOKEN', '').strip()


class _MetricsScraperUser:
    """Principal for a Prometheus scraper authenticated with ZENTINELLE_METRICS_TOKEN."""

    is_authenticated = True
    is_active = True
    pk = None
    id = None

    def __str__(self) -> str:
        return 'MetricsScraper'


class MetricsTokenAuthentication(authentication.BaseAuthentication):
    """Authenticate a Prometheus scraper using `Authorization: Bearer <ZENTINELLE_METRICS_TOKEN>`."""

    keyword = 'Bearer'

    def authenticate(self, request):
        expected = _configured_metrics_token()
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None

        presented = header[len('Bearer '):].strip()
        if not presented:
            return None

        # Hand service keys through to ZentinelleServiceKeyAuthentication.
        if presented.startswith(KeyPrefixes.SERVICE):
            return None

        if not expected:
            return None

        if not hmac.compare_digest(presented, expected):
            raise exceptions.AuthenticationFailed('Invalid metrics token')

        return (_MetricsScraperUser(), 'metrics_token')

    def authenticate_header(self, request):
        return self.keyword


class MetricsScrapePermission(BasePermission):
    """Require metrics token, service key, portal viewer role, or explicit public mode."""

    def has_permission(self, request, view):
        if _is_metrics_public():
            return True

        user = getattr(request, 'user', None)
        if isinstance(user, (_MetricsScraperUser, ZentinelleServiceUser)):
            return bool(user.is_active)

        return can_view(user)


def _collect_metrics(tenant_id=None):
    """Collect operational gauges from the database.

    When ``tenant_id`` is ``None`` (service key, metrics token, or public scrape),
    metrics are aggregated globally across all tenants. When ``tenant_id`` is set
    (portal user), metrics are scoped to that tenant.
    """
    now = timezone.now()
    since_24h = now - timedelta(hours=24)

    tenant_filter = {'tenant_id': tenant_id} if tenant_id else {}

    # 1. Agent endpoints grouped by status
    endpoint_samples = []
    try:
        rows = (
            AgentEndpoint.objects.filter(**tenant_filter)
            .values('status')
            .annotate(count=Count('id'))
            .order_by('status')
        )
        for row in rows:
            endpoint_samples.append(({'status': row['status'] or 'unknown'}, int(row['count'])))
    except Exception:
        logger.warning('Failed to collect agent endpoint metrics', exc_info=True)

    # 2. Policies grouped by enabled flag
    policy_counts = {'true': 0, 'false': 0}
    try:
        rows = (
            Policy.objects.filter(**tenant_filter)
            .values('enabled')
            .annotate(count=Count('id'))
        )
        for row in rows:
            key = 'true' if row['enabled'] else 'false'
            policy_counts[key] = int(row['count'])
    except Exception:
        logger.warning('Failed to collect policy metrics', exc_info=True)
    policy_samples = [
        ({'enabled': 'true'}, policy_counts['true']),
        ({'enabled': 'false'}, policy_counts['false']),
    ]

    # 3. Events in the last 24h
    events_24h = 0
    try:
        events_24h = Event.objects.filter(
            occurred_at__gte=since_24h,
            **tenant_filter,
        ).count()
    except Exception:
        logger.warning('Failed to collect 24h event count', exc_info=True)

    # 4. Usage cost (USD) in the last 24h
    usage_cost_24h = 0.0
    try:
        qs = UsageMetric.objects.filter(
            metric_type=UsageMetric.MetricType.AI_REQUESTS,
            occurred_at__gte=since_24h,
            **tenant_filter,
        )
        total_cost = Decimal('0')
        for meta in qs.values_list('metadata', flat=True).iterator(chunk_size=1000):
            if isinstance(meta, dict):
                raw_cost = meta.get('total_estimated_cost')
                if isinstance(raw_cost, (int, float, Decimal)) and not isinstance(raw_cost, bool):
                    total_cost += Decimal(str(raw_cost))
        usage_cost_24h = float(total_cost)
    except Exception:
        logger.warning('Failed to collect 24h usage cost', exc_info=True)

    # 5. Usage tokens in the last 24h
    usage_tokens_24h = 0
    try:
        total_tokens = UsageMetric.objects.filter(
            metric_type__in=TOKEN_METRIC_TYPES,
            occurred_at__gte=since_24h,
            **tenant_filter,
        ).aggregate(total=Sum('value'))['total']
        usage_tokens_24h = int(total_tokens or 0)
    except Exception:
        logger.warning('Failed to collect 24h usage tokens', exc_info=True)

    # 6. Pending (non-expired) approval requests
    approvals_pending = 0
    try:
        approvals_pending = ApprovalRequest.objects.filter(
            status=ApprovalRequest.Status.PENDING,
            expires_at__gt=now,
            **tenant_filter,
        ).count()
    except Exception:
        logger.warning('Failed to collect pending approvals count', exc_info=True)

    return [
        (
            'zentinelle_up',
            'Whether the Zentinelle control plane API is up (1 = up).',
            'gauge',
            [(None, 1)],
        ),
        (
            'zentinelle_agent_endpoints_total',
            'Total registered Zentinelle agent endpoints by status.',
            'gauge',
            endpoint_samples,
        ),
        (
            'zentinelle_policies_total',
            'Total governance policies by enabled state.',
            'gauge',
            policy_samples,
        ),
        (
            'zentinelle_events_24h_total',
            'Total telemetry, audit, and alert events recorded in the last 24 hours.',
            'gauge',
            [(None, events_24h)],
        ),
        (
            'zentinelle_usage_cost_usd_24h',
            'Estimated AI usage cost in USD over the last 24 hours.',
            'gauge',
            [(None, usage_cost_24h)],
        ),
        (
            'zentinelle_usage_tokens_24h_total',
            'Total AI tokens consumed over the last 24 hours.',
            'gauge',
            [(None, usage_tokens_24h)],
        ),
        (
            'zentinelle_approvals_pending_total',
            'Number of pending human approval requests awaiting decision.',
            'gauge',
            [(None, approvals_pending)],
        ),
    ]


class PrometheusMetricsView(APIView):
    """GET /api/zentinelle/v1/metrics — Prometheus 0.0.4 text exposition."""

    authentication_classes = [
        MetricsTokenAuthentication,
        ZentinelleServiceKeyAuthentication,
        *PORTAL_AUTH,
    ]
    permission_classes = [MetricsScrapePermission]

    def get(self, request):
        user = getattr(request, 'user', None)
        if (
            isinstance(user, (_MetricsScraperUser, ZentinelleServiceUser))
            or not getattr(user, 'is_authenticated', False)
        ):
            tenant_id = None
        else:
            tenant_id = get_request_tenant_id(user) or None

        families = _collect_metrics(tenant_id=tenant_id)
        body = render_prometheus_metrics(families)
        return HttpResponse(body, content_type=PROMETHEUS_CONTENT_TYPE)
