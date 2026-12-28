"""Tests for the Prometheus /api/zentinelle/v1/metrics endpoint and formatter."""
import importlib.util
import os
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

try:
    from django.test import TestCase, override_settings
    from django.utils import timezone
    from rest_framework.test import APIClient

    from zentinelle.api.views.prometheus_format import (
        PROMETHEUS_CONTENT_TYPE, escape_label_value, format_metric_line,
        render_prometheus_metrics)
    from zentinelle.models import (AgentEndpoint, APIKey, ApprovalRequest,
                                   Event, Policy, UsageMetric)
    HAS_DJANGO = True
except ImportError:
    HAS_DJANGO = False
    _FMT_PATH = (
        Path(__file__).resolve().parent.parent
        / 'api'
        / 'views'
        / 'prometheus_format.py'
    )
    _SPEC = importlib.util.spec_from_file_location('prometheus_format', _FMT_PATH)
    _MOD = importlib.util.module_from_spec(_SPEC)
    _SPEC.loader.exec_module(_MOD)
    PROMETHEUS_CONTENT_TYPE = _MOD.PROMETHEUS_CONTENT_TYPE
    escape_label_value = _MOD.escape_label_value
    format_metric_line = _MOD.format_metric_line
    render_prometheus_metrics = _MOD.render_prometheus_metrics


class PrometheusFormatterTests(unittest.TestCase):
    """Pure-Python tests for Prometheus 0.0.4 text exposition formatting."""

    def test_escape_label_value(self):
        self.assertEqual(
            escape_label_value('a"b\\c\nd'),
            'a\\"b\\\\c\\nd',
        )

    def test_format_metric_line_with_and_without_labels(self):
        self.assertEqual(format_metric_line('zentinelle_up', 1), 'zentinelle_up 1')
        self.assertEqual(
            format_metric_line('zentinelle_usage_cost_usd_24h', 12.345),
            'zentinelle_usage_cost_usd_24h 12.345',
        )
        self.assertEqual(
            format_metric_line('zentinelle_usage_cost_usd_24h', 0.0),
            'zentinelle_usage_cost_usd_24h 0',
        )
        self.assertEqual(
            format_metric_line(
                'zentinelle_agent_endpoints_total',
                4,
                {'status': 'active'},
            ),
            'zentinelle_agent_endpoints_total{status="active"} 4',
        )

    def test_render_prometheus_metrics_exposition_004(self):
        body = render_prometheus_metrics([
            ('zentinelle_up', 'Control plane up.', 'gauge', [(None, 1)]),
            (
                'zentinelle_policies_total',
                'Policies by enabled state.',
                'gauge',
                [({'enabled': 'true'}, 3), ({'enabled': 'false'}, 1)],
            ),
        ])
        self.assertTrue(body.endswith('\n'))
        self.assertIn('# HELP zentinelle_up Control plane up.', body)
        self.assertIn('# TYPE zentinelle_up gauge', body)
        self.assertIn('zentinelle_up 1', body)
        self.assertIn('zentinelle_policies_total{enabled="true"} 3', body)
        self.assertIn('zentinelle_policies_total{enabled="false"} 1', body)


if HAS_DJANGO:
    @override_settings(AUTH_MODE='local')
    class PrometheusMetricsEndpointTests(TestCase):
        """Integration tests for GET /api/zentinelle/v1/metrics."""

        def setUp(self):
            self.client = APIClient()
            self.tenant_id = 'tenant-metrics-test'
            now = timezone.now()

            self.endpoint = AgentEndpoint.objects.create(
                tenant_id=self.tenant_id,
                agent_id='metrics-agent-1',
                name='Metrics Agent 1',
                api_key_hash='hash',
                api_key_prefix='sk_agent_met',
                status=AgentEndpoint.Status.ACTIVE,
            )
            Policy.objects.create(
                tenant_id=self.tenant_id,
                name='Enabled Policy',
                policy_type=Policy.PolicyType.AI_GUARDRAIL,
                enabled=True,
            )
            Policy.objects.create(
                tenant_id=self.tenant_id,
                name='Disabled Policy',
                policy_type=Policy.PolicyType.AI_GUARDRAIL,
                enabled=False,
            )
            Event.objects.create(
                tenant_id=self.tenant_id,
                endpoint=self.endpoint,
                event_type=Event.EventType.AI_REQUEST,
                occurred_at=now - timedelta(hours=1),
            )
            UsageMetric.objects.create(
                tenant_id=self.tenant_id,
                endpoint=self.endpoint,
                category=UsageMetric.Category.API_TOKENS,
                metric_type=UsageMetric.MetricType.AI_REQUESTS,
                value=Decimal('1'),
                metadata={'total_estimated_cost': 1.25},
                occurred_at=now - timedelta(hours=1),
            )
            UsageMetric.objects.create(
                tenant_id=self.tenant_id,
                endpoint=self.endpoint,
                category=UsageMetric.Category.API_TOKENS,
                metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
                value=Decimal('500'),
                occurred_at=now - timedelta(hours=1),
            )
            ApprovalRequest.objects.create(
                tenant_id=self.tenant_id,
                endpoint_id_ext=str(self.endpoint.id),
                action='tool:deploy',
                context_digest='a' * 64,
                expires_at=now + timedelta(hours=1),
            )

        def test_unauthenticated_rejected_by_default(self):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('ZENTINELLE_METRICS_PUBLIC', None)
                os.environ.pop('ZENTINELLE_METRICS_TOKEN', None)
                response = self.client.get('/api/zentinelle/v1/metrics')
            self.assertIn(response.status_code, (401, 403))

        def test_metrics_token_auth_returns_prometheus_payload(self):
            with patch.dict(
                os.environ,
                {'ZENTINELLE_METRICS_TOKEN': 'scrape-secret-token'},
                clear=False,
            ):
                os.environ.pop('ZENTINELLE_METRICS_PUBLIC', None)
                response = self.client.get(
                    '/api/zentinelle/v1/metrics',
                    HTTP_AUTHORIZATION='Bearer scrape-secret-token',
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], PROMETHEUS_CONTENT_TYPE)
            body = response.content.decode('utf-8')
            self.assertIn('zentinelle_up 1', body)
            self.assertIn('zentinelle_agent_endpoints_total{status="active"} 1', body)
            self.assertIn('zentinelle_policies_total{enabled="true"} 1', body)
            self.assertIn('zentinelle_policies_total{enabled="false"} 1', body)
            self.assertIn('zentinelle_events_24h_total 1', body)
            self.assertIn('zentinelle_usage_cost_usd_24h 1.25', body)
            self.assertIn('zentinelle_usage_tokens_24h_total 500', body)
            self.assertIn('zentinelle_approvals_pending_total 1', body)

        def test_invalid_metrics_token_rejected(self):
            with patch.dict(
                os.environ,
                {'ZENTINELLE_METRICS_TOKEN': 'scrape-secret-token'},
                clear=False,
            ):
                os.environ.pop('ZENTINELLE_METRICS_PUBLIC', None)
                response = self.client.get(
                    '/api/zentinelle/v1/metrics',
                    HTTP_AUTHORIZATION='Bearer wrong-token',
                )
            self.assertEqual(response.status_code, 401)

        def test_service_key_auth_returns_expected_gauges(self):
            raw_key, key_hash, key_prefix = APIKey.generate_api_key(
                key_type=APIKey.KeyType.SERVICE,
            )
            APIKey.objects.create(
                tenant_id=self.tenant_id,
                name='metrics-service-key',
                key_type=APIKey.KeyType.SERVICE,
                key_hash=key_hash,
                key_prefix=key_prefix,
            )
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('ZENTINELLE_METRICS_PUBLIC', None)
                response = self.client.get(
                    '/api/zentinelle/v1/metrics',
                    HTTP_AUTHORIZATION=f'Bearer {raw_key}',
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], PROMETHEUS_CONTENT_TYPE)
            body = response.content.decode('utf-8')
            self.assertIn('zentinelle_up 1', body)
            self.assertIn('zentinelle_agent_endpoints_total{status="active"} 1', body)
            self.assertIn('zentinelle_approvals_pending_total 1', body)

        def test_public_scrape_when_explicitly_enabled(self):
            with patch.dict(
                os.environ,
                {'ZENTINELLE_METRICS_PUBLIC': 'true'},
                clear=False,
            ):
                response = self.client.get('/api/zentinelle/v1/metrics')
            self.assertEqual(response.status_code, 200)
            self.assertIn('zentinelle_up 1', response.content.decode('utf-8'))
