"""Tests for Retained Session Evidence & OpenInference Harness Correlation (#500)."""
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone as dj_timezone
from rest_framework.test import APIClient

from zentinelle.models import Event, UsageMetric
from zentinelle.services.session_evidence import (SCHEMA_VERSION,
                                                  assemble_session_evidence)
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase)

User = get_user_model()


class AssembleSessionEvidenceUnitTests(unittest.TestCase):
    """Pure-Python unit tests requiring zero Django DB."""

    def _sample_inputs(self):
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        events = [
            {
                'id': 'ev-span-root',
                'event_type': 'agent_host.span',
                'occurred_at': t0.isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'context': {'session_id': 'sess-001'},
                    'trace_id': 'a' * 32,
                    'span_id': '1' * 16,
                    'parent_span_id': '',
                    'span_name': 'claude.session',
                    'duration_ms': 2400.0,
                    'status': 1,
                    'telemetry_attributes': {
                        'openinference.span.kind': 'AGENT',
                        'service.name': 'claude-code',
                    },
                },
            },
            {
                'id': 'ev-span-llm',
                'event_type': 'agent_host.span',
                'occurred_at': (t0 + timedelta(seconds=1)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'context': {'session_id': 'sess-001'},
                    'trace_id': 'a' * 32,
                    'span_id': '2' * 16,
                    'parent_span_id': '1' * 16,
                    'span_name': 'llm.chat',
                    'duration_ms': 900.0,
                    'status': 1,
                    'telemetry_attributes': {
                        'openinference.span.kind': 'LLM',
                        'gen_ai.request.model': 'claude-3-7-sonnet',
                        'gen_ai.usage.input_tokens': 300,
                        'gen_ai.usage.output_tokens': 120,
                    },
                },
            },
            {
                'id': 'ev-tool-call',
                'event_type': 'tool_call',
                'occurred_at': (t0 + timedelta(seconds=2)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'context': {'session_id': 'sess-001'},
                    'trace_id': 'a' * 32,
                    'tool_name': 'bash',
                },
            },
            {
                'id': 'ev-policy-allow',
                'event_type': 'policy_evaluation_tool_call',
                'occurred_at': (t0 + timedelta(seconds=2, milliseconds=100)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'action': 'tool_call',
                    'context': {'session_id': 'sess-001', 'tool': 'read_file'},
                    'result': {'allowed': True, 'decision': 'allow', 'reason': 'ok'},
                    'trace_id': 'a' * 32,
                },
            },
            {
                'id': 'ev-policy-deny',
                'event_type': 'policy_violation',
                'occurred_at': (t0 + timedelta(seconds=3)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'action': 'tool_call',
                    'context': {'session_id': 'sess-001', 'tool': 'rm_rf'},
                    'result': {
                        'allowed': False,
                        'decision': 'deny',
                        'reason': 'destructive command blocked',
                    },
                    'trace_id': 'a' * 32,
                },
            },
            {
                'id': 'ev-approval-hold',
                'event_type': 'policy_evaluation_tool_call',
                'occurred_at': (t0 + timedelta(seconds=4)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'action': 'tool_call',
                    'context': {'session_id': 'sess-001', 'tool': 'deploy_prod'},
                    'result': {
                        'allowed': False,
                        'decision': 'ask',
                        'reason': 'requires human approval',
                    },
                    'approval_request_id': 'apr-12345',
                    'trace_id': 'b' * 32,
                },
            },
            {
                'id': 'ev-outcome',
                'event_type': 'task_outcome',
                'occurred_at': (t0 + timedelta(seconds=6)).isoformat(),
                'agent_id': 'agent-claude-1',
                'payload': {
                    'session_id': 'sess-001',
                    'status': 'completed',
                    'tools_called': ['bash', 'read_file'],
                    'assertion_results': {'all_passed': True},
                },
            },
        ]
        usage_rows = [
            {
                'id': 'u-1',
                'metric_type': 'ai_total_tokens',
                'value': Decimal('1500'),
                'ai_model': 'claude-3-7-sonnet',
                'agent_id': 'agent-claude-1',
                'occurred_at': (t0 + timedelta(seconds=1)).isoformat(),
                'metadata': {'session_id': 'sess-001', 'cost_usd': 0.0125},
            },
            {
                'id': 'u-2',
                'metric_type': 'ai_total_tokens',
                'value': Decimal('500'),
                'ai_model': 'gpt-4o-mini',
                'agent_id': 'agent-claude-1',
                'occurred_at': (t0 + timedelta(seconds=5)).isoformat(),
                'metadata': {'session_id': 'sess-001', 'estimated_cost_usd': 0.0025},
            },
        ]
        return events, usage_rows

    def test_correlates_spans_tools_policy_approvals_outcome_and_usage(self):
        events, usage_rows = self._sample_inputs()
        bundle = assemble_session_evidence('tenant-1', 'sess-001', events, usage_rows)

        self.assertEqual(bundle['schema'], SCHEMA_VERSION)
        self.assertEqual(bundle['tenant_id'], 'tenant-1')
        self.assertEqual(bundle['session_id'], 'sess-001')
        self.assertEqual(bundle['harness'], 'claude')
        self.assertEqual(bundle['trace_ids'], ['a' * 32, 'b' * 32])
        self.assertEqual(bundle['agent_ids'], ['agent-claude-1'])
        self.assertEqual(bundle['models_used'], ['claude-3-7-sonnet', 'gpt-4o-mini'])
        self.assertEqual(
            bundle['tools_invoked'],
            ['bash', 'deploy_prod', 'read_file', 'rm_rf'],
        )
        self.assertEqual(
            bundle['policy_decisions'],
            {'allowed': 1, 'denied': 1, 'ask': 1},
        )
        self.assertEqual(bundle['total_tokens'], 2000)
        self.assertAlmostEqual(bundle['total_cost_usd'], 0.015, places=6)
        self.assertEqual(bundle['outcome'], 'completed')
        self.assertEqual(bundle['event_count'], 7)
        self.assertEqual(bundle['usage_count'], 2)
        self.assertEqual(len(bundle['evidence_digest']), 64)

        kinds = [item['kind'] for item in bundle['timeline']]
        self.assertEqual(
            kinds,
            [
                'span',
                'span',
                'tool_call',
                'policy_decision',
                'policy_decision',
                'approval_hold',
                'task_outcome',
            ],
        )
        self.assertEqual(bundle['timeline'][0]['openinference_span_kind'], 'AGENT')
        self.assertEqual(bundle['timeline'][5]['approval_request_id'], 'apr-12345')
        self.assertTrue(bundle['timeline'][6]['assertions_passed'])

    def test_evidence_digest_is_deterministic_across_input_order(self):
        events, usage_rows = self._sample_inputs()
        b1 = assemble_session_evidence('tenant-1', 'sess-001', events, usage_rows)
        b2 = assemble_session_evidence(
            'tenant-1',
            'sess-001',
            list(reversed(events)),
            list(reversed(usage_rows)),
        )
        self.assertEqual(b1['evidence_digest'], b2['evidence_digest'])
        self.assertEqual(b1['timeline'], b2['timeline'])

        # Mutating an event changes the digest
        events_mutated = list(events)
        events_mutated[-1] = {
            **events[-1],
            'payload': {**events[-1]['payload'], 'status': 'failed'},
        }
        b3 = assemble_session_evidence('tenant-1', 'sess-001', events_mutated, usage_rows)
        self.assertNotEqual(b1['evidence_digest'], b3['evidence_digest'])
        self.assertEqual(b3['outcome'], 'failed')

    def test_harness_extraction_variants(self):
        cases = [
            ({'service.name': 'claude-code'}, 'claude'),
            ({'service.name': 'openai-codex-cli'}, 'codex'),
            ({'agent.framework': 'langgraph'}, 'langgraph'),
            ({'agent.framework': 'aws-strands'}, 'strands'),
            ({'service.name': 'agterm-runner'}, 'agterm'),
            ({'agent.harness': 'factory'}, 'factory'),
            ({'gen_ai.request.model': 'claude-3-7-sonnet'}, 'unknown'),
        ]
        for attrs, expected in cases:
            bundle = assemble_session_evidence(
                't1',
                'sess-h',
                [{
                    'event_type': 'agent_host.span',
                    'occurred_at': '2026-06-01T12:00:00Z',
                    'payload': {
                        'span_id': '1' * 16,
                        'telemetry_attributes': attrs,
                    },
                }],
                [],
            )
            self.assertEqual(bundle['harness'], expected, msg=f'attrs={attrs}')


@override_settings(AUTH_MODE='local')
class SessionEvidenceAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user(
            username='viewer-sessions',
            email='viewer-sessions@example.com',
            password='password123',
        )
        self.viewer.tenant_id = TENANT_A
        self.client_api = APIClient()
        self.client_api.force_authenticate(user=self.viewer)

        self.now = dj_timezone.now()

        # Tenant A: session 'sess-a1' with span, policy denial, outcome, and usage
        Event.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            event_type='agent_host.span',
            event_category=Event.Category.TELEMETRY,
            occurred_at=self.now - timedelta(minutes=10),
            payload={
                'context': {'session_id': 'sess-a1'},
                'trace_id': 'a' * 32,
                'span_id': '1' * 16,
                'span_name': 'agent.run',
                'duration_ms': 450.0,
                'status': 1,
                'telemetry_attributes': {
                    'openinference.span.kind': 'AGENT',
                    'service.name': 'langgraph',
                    'gen_ai.request.model': 'claude-3-7-sonnet',
                },
            },
        )
        Event.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            event_type='policy_violation',
            event_category=Event.Category.ALERT,
            occurred_at=self.now - timedelta(minutes=9),
            payload={
                'action': 'tool_call',
                'context': {'session_id': 'sess-a1', 'tool': 'shell'},
                'result': {'allowed': False, 'decision': 'deny', 'reason': 'blocked'},
                'trace_id': 'a' * 32,
            },
        )
        Event.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            event_type='task_outcome',
            event_category=Event.Category.TELEMETRY,
            occurred_at=self.now - timedelta(minutes=8),
            correlation_id='sess-a1',
            payload={
                'session_id': 'sess-a1',
                'status': 'completed',
            },
        )
        UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_TOTAL_TOKENS,
            value=Decimal('1200'),
            unit='tokens',
            ai_provider='anthropic',
            ai_model='claude-3-7-sonnet',
            occurred_at=self.now - timedelta(minutes=9),
            metadata={'session_id': 'sess-a1', 'cost_usd': 0.008},
        )

        # Tenant B: session 'sess-b-only' and colliding 'sess-a1' (must NEVER leak to Tenant A)
        Event.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            event_type='agent_host.span',
            event_category=Event.Category.TELEMETRY,
            occurred_at=self.now - timedelta(minutes=2),
            payload={
                'context': {'session_id': 'sess-b-only'},
                'trace_id': 'b' * 32,
                'span_id': '2' * 16,
                'span_name': 'codex.run',
                'telemetry_attributes': {'service.name': 'codex'},
            },
        )
        Event.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            event_type='policy_violation',
            event_category=Event.Category.ALERT,
            occurred_at=self.now - timedelta(minutes=1),
            payload={
                'action': 'tool_call',
                'context': {'session_id': 'sess-a1', 'tool': 'tenant_b_secret_tool'},
                'result': {'allowed': False, 'decision': 'deny', 'reason': 'tenant-b'},
            },
        )

    def test_list_sessions_viewer_access_and_tenant_isolation(self):
        response = self.client_api.get(reverse('zentinelle:sessions-list'))
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['window_days'], 30)
        self.assertEqual(body['limit'], 50)
        sessions = body['sessions']
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]['session_id'], 'sess-a1')
        self.assertEqual(sessions[0]['harness'], 'langgraph')
        self.assertEqual(sessions[0]['event_count'], 3)
        self.assertEqual(sessions[0]['policy_decisions']['denied'], 1)
        self.assertEqual(sessions[0]['outcome'], 'completed')

    def test_list_sessions_clamps_window_days_and_limit(self):
        resp_low = self.client_api.get(
            reverse('zentinelle:sessions-list'),
            {'window_days': 0, 'limit': -5},
        )
        self.assertEqual(resp_low.status_code, 200)
        self.assertEqual(resp_low.json()['window_days'], 1)
        self.assertEqual(resp_low.json()['limit'], 1)

        resp_high = self.client_api.get(
            reverse('zentinelle:sessions-list'),
            {'window_days': 9999, 'limit': 9999},
        )
        self.assertEqual(resp_high.status_code, 200)
        self.assertEqual(resp_high.json()['window_days'], 365)
        self.assertEqual(resp_high.json()['limit'], 200)

        resp_bad = self.client_api.get(
            reverse('zentinelle:sessions-list'),
            {'window_days': 'abc'},
        )
        self.assertEqual(resp_bad.status_code, 400)

    def test_session_evidence_returns_bundle_and_isolates_tenants(self):
        response = self.client_api.get(
            reverse('zentinelle:session-evidence', kwargs={'session_id': 'sess-a1'}),
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['schema'], SCHEMA_VERSION)
        self.assertEqual(body['tenant_id'], TENANT_A)
        self.assertEqual(body['session_id'], 'sess-a1')
        self.assertEqual(body['harness'], 'langgraph')
        self.assertEqual(body['total_tokens'], 1200)
        self.assertAlmostEqual(body['total_cost_usd'], 0.008, places=6)
        self.assertEqual(body['outcome'], 'completed')
        self.assertEqual(body['event_count'], 3)
        self.assertNotIn('tenant_b_secret_tool', body['tools_invoked'])
        self.assertEqual(len(body['evidence_digest']), 64)
        self.assertNotIn('Content-Disposition', response)

    def test_session_evidence_404_for_unknown_and_other_tenant(self):
        missing = self.client_api.get(
            reverse('zentinelle:session-evidence', kwargs={'session_id': 'does-not-exist'}),
        )
        self.assertEqual(missing.status_code, 404)

        other_tenant = self.client_api.get(
            reverse('zentinelle:session-evidence', kwargs={'session_id': 'sess-b-only'}),
        )
        self.assertEqual(other_tenant.status_code, 404)

    def test_session_evidence_download_header(self):
        for flag in ('1', 'true'):
            response = self.client_api.get(
                reverse('zentinelle:session-evidence', kwargs={'session_id': 'sess-a1'}),
                {'download': flag},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response['Content-Disposition'],
                'attachment; filename="zentinelle-session-sess-a1.evidence.json"',
            )

    def test_unauthenticated_denied_in_local_mode(self):
        anon = APIClient()
        self.assertIn(
            anon.get(reverse('zentinelle:sessions-list')).status_code,
            [401, 403],
        )
        self.assertIn(
            anon.get(
                reverse('zentinelle:session-evidence', kwargs={'session_id': 'sess-a1'}),
            ).status_code,
            [401, 403],
        )
