"""Tests for FinOps Burn-Rate Forecasting, Optimization Insights (#584), and Ingest Metering (#593)."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.roles import ROLE_VIEWER, assign_role, ensure_groups_exist
from zentinelle.models import Event, Policy, RetentionPolicy, UsageMetric
from zentinelle.services.finops_insights import (
    compute_burn_rate_forecast, compute_ingest_metering_summary,
    compute_optimization_insights)
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase)

User = get_user_model()


# ---------------------------------------------------------------------------
# Pure-Python unit tests (zero DB required)
# ---------------------------------------------------------------------------


def test_burn_rate_forecast_trend_and_budget_exhaustion():
    daily_costs = [
        {'date': '2026-12-01', 'cost_usd': 10.0},
        {'date': '2026-12-02', 'cost_usd': 10.0},
        {'date': '2026-12-03', 'cost_usd': 15.0},
        {'date': '2026-12-04', 'cost_usd': 15.0},
    ]
    result = compute_burn_rate_forecast(
        daily_costs,
        monthly_budget_usd=400.0,
        period_days=4,
    )
    assert result['total_spend_usd'] == 50.0
    assert result['avg_daily_spend_usd'] == 12.5
    assert result['projected_30d_spend_usd'] == 375.0
    assert result['trend_pct'] == 50.0
    # Remaining budget = 350.0 / 12.5 = 28.0 days
    assert result['days_until_budget_exhausted'] == 28.0
    assert result['status'] == 'warning'


def test_burn_rate_forecast_critical_when_projected_exceeds_budget():
    daily_costs = [
        {'date': '2026-12-01', 'cost_usd': 25.0},
        {'date': '2026-12-02', 'cost_usd': 25.0},
    ]
    result = compute_burn_rate_forecast(
        daily_costs,
        monthly_budget_usd=500.0,
        period_days=2,
    )
    assert result['projected_30d_spend_usd'] == 750.0
    assert result['days_until_budget_exhausted'] == 18.0
    assert result['status'] == 'critical'


def test_burn_rate_forecast_zero_spend_edge_case():
    result = compute_burn_rate_forecast(
        [],
        monthly_budget_usd=1000.0,
        period_days=30,
    )
    assert result['total_spend_usd'] == 0.0
    assert result['avg_daily_spend_usd'] == 0.0
    assert result['projected_30d_spend_usd'] == 0.0
    assert result['trend_pct'] == 0.0
    assert result['days_until_budget_exhausted'] is None
    assert result['status'] == 'healthy'


def test_optimization_insights_cache_flagship_and_context_bloat():
    rows = [
        {
            'provider': 'anthropic',
            'model': 'claude-3-opus',
            'tokens': 300_000,
            'cached_tokens': 10_000,
            'cost_usd': 120.0,
            'requests': 10,
        },
    ]
    insights = compute_optimization_insights(rows, high_cost_threshold_usd=50.0)
    by_type = {item['type']: item for item in insights}

    assert set(by_type.keys()) == {
        'prompt_cache_opportunity',
        'model_downgrade_candidate',
        'low_efficiency_volume',
    }
    assert by_type['prompt_cache_opportunity']['estimated_savings_usd'] == 42.0
    assert by_type['model_downgrade_candidate']['estimated_savings_usd'] == 72.0
    assert by_type['low_efficiency_volume']['metrics']['avg_tokens_per_request'] == 30_000.0
    # Sorted descending by estimated_savings_usd
    assert insights[0]['type'] == 'model_downgrade_candidate'


def test_optimization_insights_clean_low_cost_fleet_emits_none():
    rows = [
        {
            'provider': 'openai',
            'model': 'gpt-4o-mini',
            'tokens': 50_000,
            'cached_tokens': 25_000,
            'cost_usd': 4.5,
            'requests': 100,
        },
    ]
    assert compute_optimization_insights(rows) == []


def test_ingest_metering_summary_rates():
    one_gb = 1024 ** 3
    summary = compute_ingest_metering_summary(
        event_count=600,
        usage_count=300,
        approx_bytes=3 * one_gb,
        window_days=30,
        retention_tier='extended_90d',
    )
    assert summary['window_days'] == 30
    assert summary['retention_tier'] == 'extended_90d'
    assert summary['total_data_points'] == 900
    assert summary['data_points_per_day'] == 30.0
    assert summary['estimated_bytes'] == 3 * one_gb
    assert summary['gb_per_day'] == 0.1
    assert summary['breakdown'] == {'events': 600, 'usage_metrics': 300}


# ---------------------------------------------------------------------------
# Django API tests (auth, viewer access, window_days clamping, tenant isolation)
# ---------------------------------------------------------------------------


@override_settings(AUTH_MODE='local')
class FinOpsInsightsAndMeteringAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        ensure_groups_exist()
        self.viewer = User.objects.create_user(
            username='viewer-finops',
            email='viewer-finops@example.com',
            password='password123',
        )
        assign_role(self.viewer, ROLE_VIEWER)
        self.viewer.tenant_id = TENANT_A

        self.client_api = APIClient()
        self.client_api.force_authenticate(user=self.viewer)
        self.anon_client = APIClient()

        now = timezone.now()

        Policy.objects.create(
            tenant_id=TENANT_A,
            name='Tenant A Monthly Budget',
            policy_type=Policy.PolicyType.BUDGET_LIMIT,
            config={'monthly_budget_usd': 500.0},
            enabled=True,
        )
        RetentionPolicy.objects.create(
            tenant_id=TENANT_A,
            name='Tenant A 90d Retention',
            entity_type=RetentionPolicy.EntityType.ALL,
            retention_days=90,
            enabled=True,
        )

        # Tenant A usage (flagship model with low cache hit -> triggers insights)
        UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
            value=Decimal('100000'),
            unit='tokens',
            ai_provider='anthropic',
            ai_model='claude-3-opus',
            ai_request_id='req-a-1',
            metadata={'cost_usd': '80.00'},
            occurred_at=now - timedelta(days=2),
        )
        UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_REQUESTS,
            value=Decimal('2'),
            unit='count',
            ai_provider='anthropic',
            ai_model='claude-3-opus',
            ai_request_id='req-a-1',
            metadata={'cost_usd': '0'},
            occurred_at=now - timedelta(days=2),
        )
        Event.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            event_type=Event.EventType.AI_REQUEST,
            event_category=Event.Category.AUDIT,
            payload={'model': 'claude-3-opus', 'prompt_tokens': 100000},
            occurred_at=now - timedelta(days=1),
        )

        # Tenant B data — must NEVER leak into Tenant A responses
        UsageMetric.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
            value=Decimal('500000'),
            unit='tokens',
            ai_provider='openai',
            ai_model='gpt-5',
            ai_request_id='req-b-secret',
            metadata={'cost_usd': '999.00'},
            occurred_at=now - timedelta(hours=3),
        )
        Event.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            event_type=Event.EventType.AI_REQUEST,
            event_category=Event.Category.AUDIT,
            payload={'secret': 'tenant-b-only'},
            occurred_at=now - timedelta(hours=3),
        )

    def test_requires_authentication(self):
        for name in ('zentinelle:finops-insights', 'zentinelle:finops-metering'):
            resp = self.anon_client.get(reverse(name))
            assert resp.status_code in (401, 403)

    def test_finops_insights_viewer_access_and_tenant_isolation(self):
        url = reverse('zentinelle:finops-insights')
        resp = self.client_api.get(url, {'window_days': 30})
        assert resp.status_code == 200
        body = resp.json()

        assert body['tenant_id'] == TENANT_A
        assert body['window_days'] == 30
        forecast = body['burn_rate_forecast']
        assert forecast['total_spend_usd'] == 80.0
        assert forecast['monthly_budget_usd'] == 500.0

        models = [row['model'] for row in body['model_breakdown']]
        assert models == ['claude-3-opus']
        assert 'gpt-5' not in models

        insight_types = {item['type'] for item in body['optimization_insights']}
        assert 'prompt_cache_opportunity' in insight_types
        assert 'model_downgrade_candidate' in insight_types
        assert 'low_efficiency_volume' in insight_types
        assert body['total_estimated_savings_usd'] > 0

    def test_ingest_metering_viewer_access_and_tenant_isolation(self):
        url = reverse('zentinelle:finops-metering')
        resp = self.client_api.get(url, {'window_days': 30})
        assert resp.status_code == 200
        body = resp.json()

        assert body['tenant_id'] == TENANT_A
        assert body['window_days'] == 30
        assert body['retention_tier'] == 'extended_90d'
        assert body['breakdown'] == {'events': 1, 'usage_metrics': 2}
        assert body['total_data_points'] == 3
        assert body['data_points_per_day'] == 0.1
        assert body['estimated_bytes'] > 0
        assert body['gb_per_day'] >= 0

    def test_window_days_clamping_and_validation(self):
        for name in ('zentinelle:finops-insights', 'zentinelle:finops-metering'):
            url = reverse(name)

            low = self.client_api.get(url, {'window_days': 0})
            assert low.status_code == 200
            assert low.json()['window_days'] == 1

            high = self.client_api.get(url, {'window_days': 9999})
            assert high.status_code == 200
            assert high.json()['window_days'] == 365

            bad = self.client_api.get(url, {'window_days': 'not-a-number'})
            assert bad.status_code == 400
