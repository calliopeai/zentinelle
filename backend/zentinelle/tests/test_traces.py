"""Tests for Trace Tree API endpoints (GET /api/zentinelle/v1/traces and /traces/<trace_id>)."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.models import Event
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase,
                                                  make_agent)

User = get_user_model()


def _create_span(
    tenant_id,
    endpoint,
    *,
    trace_id,
    span_id,
    parent_span_id='',
    span_name='agent.turn',
    span_kind=1,
    duration_ms=250.0,
    status=1,
    session_id='sess-1',
    telemetry_attributes=None,
    occurred_at=None,
):
    return Event.objects.create(
        tenant_id=tenant_id,
        endpoint=endpoint,
        event_type='agent_host.span',
        event_category=Event.Category.TELEMETRY,
        occurred_at=occurred_at or timezone.now(),
        payload={
            'context': {'session_id': session_id},
            'trace_id': trace_id,
            'span_id': span_id,
            'parent_span_id': parent_span_id,
            'span_name': span_name,
            'span_kind': span_kind,
            'duration_ms': duration_ms,
            'status': status,
            'telemetry_attributes': telemetry_attributes or {},
        },
    )


@override_settings(AUTH_MODE='local')
class TraceTreeAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user(
            username='viewer-traces',
            email='viewer@example.com',
            password='password123',
        )
        self.viewer.tenant_id = TENANT_A
        self.client_api = APIClient()
        self.client_api.force_authenticate(user=self.viewer)

        self.now = timezone.now()
        self.trace_1 = 'a' * 32
        self.trace_2 = 'b' * 32
        self.trace_other = 'c' * 32

        # Trace 1: root + child LLM span with model and error
        _create_span(
            TENANT_A,
            self.agent_a,
            trace_id=self.trace_1,
            span_id='1' * 16,
            parent_span_id='',
            span_name='agent.run',
            span_kind=1,
            duration_ms=1200.0,
            status=1,
            session_id='sess-alpha',
            telemetry_attributes={'openinference.span.kind': 'AGENT'},
            occurred_at=self.now - timedelta(minutes=10),
        )
        _create_span(
            TENANT_A,
            self.agent_a,
            trace_id=self.trace_1,
            span_id='2' * 16,
            parent_span_id='1' * 16,
            span_name='llm.chat',
            span_kind=3,
            duration_ms=800.0,
            status=2,
            session_id='sess-alpha',
            telemetry_attributes={
                'gen_ai.request.model': 'claude-3-7-sonnet',
                'gen_ai.usage.input_tokens': 420,
                'openinference.span.kind': 'LLM',
            },
            occurred_at=self.now - timedelta(minutes=10) + timedelta(milliseconds=300),
        )

        # Trace 2: newer trace on second agent in Tenant A
        self.agent_a2, _ = make_agent(TENANT_A, agent_id='agent-two')
        _create_span(
            TENANT_A,
            self.agent_a2,
            trace_id=self.trace_2,
            span_id='3' * 16,
            parent_span_id='',
            span_name='tool.search',
            span_kind=3,
            duration_ms=150.0,
            status=1,
            session_id='sess-beta',
            telemetry_attributes={'gen_ai.response.model': 'gpt-4o'},
            occurred_at=self.now - timedelta(minutes=2),
        )

        # Trace in Tenant B (must never leak to Tenant A)
        _create_span(
            TENANT_B,
            self.agent_b,
            trace_id=self.trace_other,
            span_id='4' * 16,
            parent_span_id='',
            span_name='tenant_b.root',
            duration_ms=500.0,
            status=1,
            session_id='sess-b',
            occurred_at=self.now - timedelta(minutes=1),
        )

    def test_list_traces_groups_and_scopes_to_tenant(self):
        response = self.client_api.get(reverse('zentinelle:traces-list'))
        self.assertEqual(response.status_code, 200)
        traces = response.json()['traces']
        self.assertEqual(len(traces), 2)

        # Ordered newest first
        self.assertEqual(traces[0]['trace_id'], self.trace_2)
        self.assertEqual(traces[0]['agent_id'], 'agent-two')
        self.assertEqual(traces[0]['root_span_name'], 'tool.search')
        self.assertEqual(traces[0]['span_count'], 1)
        self.assertFalse(traces[0]['has_errors'])
        self.assertEqual(traces[0]['models'], ['gpt-4o'])

        t1 = traces[1]
        self.assertEqual(t1['trace_id'], self.trace_1)
        self.assertEqual(t1['session_id'], 'sess-alpha')
        self.assertEqual(t1['agent_id'], self.agent_a.agent_id)
        self.assertEqual(t1['root_span_name'], 'agent.run')
        self.assertEqual(t1['span_count'], 2)
        self.assertEqual(t1['total_duration_ms'], 1200.0)
        self.assertTrue(t1['has_errors'])
        self.assertEqual(t1['models'], ['claude-3-7-sonnet'])

    def test_list_traces_supports_filters_and_limit(self):
        by_agent = self.client_api.get(
            reverse('zentinelle:traces-list'),
            {'agent_id': 'agent-two'},
        )
        self.assertEqual(by_agent.status_code, 200)
        self.assertEqual([t['trace_id'] for t in by_agent.json()['traces']], [self.trace_2])

        by_session = self.client_api.get(
            reverse('zentinelle:traces-list'),
            {'session_id': 'sess-alpha'},
        )
        self.assertEqual(by_session.status_code, 200)
        self.assertEqual([t['trace_id'] for t in by_session.json()['traces']], [self.trace_1])

        limited = self.client_api.get(
            reverse('zentinelle:traces-list'),
            {'limit': 1},
        )
        self.assertEqual(limited.status_code, 200)
        self.assertEqual(len(limited.json()['traces']), 1)

    def test_list_traces_rejects_invalid_params(self):
        self.assertEqual(
            self.client_api.get(reverse('zentinelle:traces-list'), {'window_hours': 'abc'}).status_code,
            400,
        )
        self.assertEqual(
            self.client_api.get(reverse('zentinelle:traces-list'), {'window_hours': 0}).status_code,
            400,
        )
        self.assertEqual(
            self.client_api.get(reverse('zentinelle:traces-list'), {'limit': 0}).status_code,
            400,
        )

    def test_trace_detail_returns_ordered_waterfall(self):
        response = self.client_api.get(
            reverse('zentinelle:traces-detail', kwargs={'trace_id': self.trace_1}),
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['trace_id'], self.trace_1)
        self.assertEqual(body['session_id'], 'sess-alpha')
        self.assertEqual(body['agent_id'], self.agent_a.agent_id)
        self.assertEqual(body['span_count'], 2)
        self.assertEqual(body['total_duration_ms'], 1200.0)

        spans = body['spans']
        self.assertEqual(len(spans), 2)
        self.assertEqual(spans[0]['span_id'], '1' * 16)
        self.assertEqual(spans[0]['parent_span_id'], '')
        self.assertEqual(spans[0]['offset_ms'], 0.0)
        self.assertEqual(spans[1]['span_id'], '2' * 16)
        self.assertEqual(spans[1]['parent_span_id'], '1' * 16)
        self.assertEqual(spans[1]['offset_ms'], 300.0)
        self.assertEqual(spans[1]['duration_ms'], 800.0)
        self.assertEqual(spans[1]['status'], 2)
        self.assertEqual(spans[1]['telemetry_attributes']['gen_ai.request.model'], 'claude-3-7-sonnet')

    def test_trace_detail_enforces_tenant_isolation(self):
        response = self.client_api.get(
            reverse('zentinelle:traces-detail', kwargs={'trace_id': self.trace_other}),
        )
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_request_is_denied_in_local_mode(self):
        anon = APIClient()
        self.assertIn(anon.get(reverse('zentinelle:traces-list')).status_code, [401, 403])
        self.assertIn(
            anon.get(reverse('zentinelle:traces-detail', kwargs={'trace_id': self.trace_1})).status_code,
            [401, 403],
        )

    def test_open_mode_allows_unauthenticated_read(self):
        with override_settings(AUTH_MODE='open'):
            anon = APIClient()
            response = anon.get(reverse('zentinelle:traces-list'))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()['traces']), 2)
