"""Tests for runaway agent loop detection and SIEM (CEF / NDJSON) export (#591)."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from zentinelle.services.loop_detector import (detect_runaway_loop,
                                               escape_cef_extension,
                                               escape_cef_header,
                                               format_event_cef,
                                               format_event_ndjson)


class TestLoopDetectorUnit(unittest.TestCase):
    """Pure unit tests for deterministic runaway loop detection."""

    def test_empty_and_clean_runs_return_none(self):
        empty = detect_runaway_loop([])
        self.assertFalse(empty['is_loop'])
        self.assertEqual(empty['recommended_action'], 'none')
        self.assertEqual(empty['signals'], [])
        self.assertEqual(empty['total_calls'], 0)

        clean = detect_runaway_loop([
            {'tool': 'search', 'args': {'q': 'docs'}, 'status': 'ok'},
            {'tool': 'read_file', 'args': {'path': 'README.md'}, 'status': 'ok'},
            {'tool': 'edit_file', 'args': {'path': 'app.py', 'line': 10}, 'status': 'ok'},
            {'tool': 'run_tests', 'args': {'suite': 'unit'}, 'status': 'ok'},
        ])
        self.assertFalse(clean['is_loop'])
        self.assertEqual(clean['recommended_action'], 'none')
        self.assertEqual(clean['signals'], [])
        self.assertEqual(clean['total_calls'], 4)

    def test_identical_repeat_contain_and_stop(self):
        # Canonical JSON: key order in args must hash identically
        calls = [
            {'tool': 'fetch_url', 'args': {'a': 1, 'b': 2}, 'status': 'ok'},
            {'tool': 'fetch_url', 'args': {'b': 2, 'a': 1}, 'status': 'ok'},
            {'tool': 'fetch_url', 'args': {'a': 1, 'b': 2}, 'status': 'ok'},
            {'tool': 'fetch_url', 'args': {'b': 2, 'a': 1}, 'status': 'ok'},
        ]
        res = detect_runaway_loop(calls, max_repeats=4)
        self.assertTrue(res['is_loop'])
        self.assertEqual(res['recommended_action'], 'contain')
        self.assertEqual(len(res['signals']), 1)
        self.assertEqual(res['signals'][0]['type'], 'identical_repeat')
        self.assertEqual(res['signals'][0]['count'], 4)

        # 2x threshold escalates to stop
        severe = detect_runaway_loop(calls * 2, max_repeats=4)
        self.assertTrue(severe['is_loop'])
        self.assertEqual(severe['recommended_action'], 'stop')

    def test_ping_pong_cycle_contain_and_stop(self):
        calls = [
            {'tool': 'tool_a', 'args': {'id': 1}},
            {'tool': 'tool_b', 'args': {'id': 2}},
            {'tool': 'tool_a', 'args': {'id': 1}},
            {'tool': 'tool_b', 'args': {'id': 2}},
            {'tool': 'tool_a', 'args': {'id': 1}},
            {'tool': 'tool_b', 'args': {'id': 2}},
        ]
        res = detect_runaway_loop(calls, max_repeats=10, max_ping_pong_cycles=3)
        self.assertTrue(res['is_loop'])
        self.assertEqual(res['recommended_action'], 'contain')
        self.assertEqual([s['type'] for s in res['signals']], ['ping_pong_cycle'])
        self.assertEqual(res['signals'][0]['cycles'], 3)
        self.assertEqual(res['signals'][0]['tools'], ['tool_a', 'tool_b'])

        severe = detect_runaway_loop(calls * 2, max_repeats=20, max_ping_pong_cycles=3)
        self.assertTrue(severe['is_loop'])
        self.assertEqual(severe['recommended_action'], 'stop')

    def test_error_streak_status_and_error_flag(self):
        calls = [
            {'tool': 't1', 'args': {'i': 1}, 'status': 'ok'},
            {'tool': 't2', 'args': {'i': 2}, 'status': 'error'},
            {'tool': 't3', 'args': {'i': 3}, 'error': 'timeout'},
            {'tool': 't4', 'args': {'i': 4}, 'status': 'ERROR'},
        ]
        res = detect_runaway_loop(calls, max_error_streak=3)
        self.assertTrue(res['is_loop'])
        self.assertEqual(res['recommended_action'], 'contain')
        self.assertEqual([s['type'] for s in res['signals']], ['error_streak'])
        self.assertEqual(res['signals'][0]['streak'], 3)

    def test_velocity_burst_iso_and_epoch_timestamps(self):
        base = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        burst_calls = [
            {
                'tool': f'tool_{i}',
                'args': {'i': i},
                'timestamp': (base + timedelta(seconds=i)).isoformat().replace('+00:00', 'Z'),
            }
            for i in range(30)
        ]
        res = detect_runaway_loop(burst_calls, max_calls_per_minute=30)
        self.assertTrue(res['is_loop'])
        self.assertEqual(res['recommended_action'], 'contain')
        self.assertEqual([s['type'] for s in res['signals']], ['velocity_burst'])
        self.assertEqual(res['signals'][0]['calls_in_window'], 30)

        # Spread out across 10 minutes should NOT trigger velocity_burst
        epoch_base = 1750000000.0
        slow_calls = [
            {
                'tool': f'tool_{i}',
                'args': {'i': i},
                'timestamp': epoch_base + i * 20.0,
            }
            for i in range(30)
        ]
        res_slow = detect_runaway_loop(slow_calls, max_calls_per_minute=30)
        self.assertFalse(res_slow['is_loop'])
        self.assertEqual(res_slow['recommended_action'], 'none')

    def test_multiple_signals_escalate_to_stop(self):
        calls = [
            {'tool': 'retry_tool', 'args': {'x': 1}, 'status': 'error'}
            for _ in range(4)
        ]
        res = detect_runaway_loop(calls, max_repeats=4, max_error_streak=3)
        self.assertTrue(res['is_loop'])
        self.assertEqual(res['recommended_action'], 'stop')
        signal_types = {s['type'] for s in res['signals']}
        self.assertEqual(signal_types, {'identical_repeat', 'error_streak'})


class TestSiemFormattingUnit(unittest.TestCase):
    """Pure unit tests for CEF escaping and CEF/NDJSON event formatting."""

    def test_cef_escaping_prevents_header_and_newline_injection(self):
        malicious = 'bad|pipe\\slash=eq\r\nCEF:0|Fake|Injected|1.0|99|evil|10|'
        escaped_hdr = escape_cef_header(malicious)
        escaped_ext = escape_cef_extension(malicious)

        for escaped in (escaped_hdr, escaped_ext):
            self.assertNotIn('\n', escaped)
            self.assertNotIn('\r', escaped)
            self.assertIn('\\|', escaped)
            self.assertIn('\\\\', escaped)
            self.assertIn('\\=', escaped)
            self.assertIn('\\r\\n', escaped)

    def test_format_event_cef_structure_and_single_line(self):
        event = {
            'id': 'evt-123',
            'tenant_id': 'tenant-a',
            'event_type': 'policy|violation\ninjected',
            'name': 'Policy=Violation\r\nFake',
            'event_category': 'alert',
            'status': 'processed',
            'user_identifier': 'alice=admin',
            'occurred_at': '2026-06-01T12:00:00+00:00',
            'payload': {'rule': 'no-pii', 'note': 'line1\nline2'},
        }
        line = format_event_cef(event)
        self.assertTrue(line.startswith('CEF:0|CalliopeAI|Zentinelle|1.0|'))
        self.assertNotIn('\n', line)
        self.assertNotIn('\r', line)
        self.assertIn('policy\\|violation\\ninjected', line)
        self.assertIn('suser=alice\\=admin', line)
        self.assertIn('tenantId=tenant-a', line)

    def test_format_event_ndjson_single_line_valid_json(self):
        event = {
            'id': 'evt-456',
            'tenant_id': 'tenant-a',
            'event_type': 'tool_call',
            'payload': {'output': 'line1\nline2\r\nline3'},
        }
        line = format_event_ndjson(event)
        self.assertNotIn('\n', line)
        self.assertNotIn('\r', line)
        parsed = json.loads(line)
        self.assertEqual(parsed['id'], 'evt-456')
        self.assertEqual(parsed['payload']['output'], 'line1\nline2\r\nline3')


try:
    from django.test import TestCase, override_settings
    from django.utils import timezone as dj_timezone
    from rest_framework.test import APIClient

    from zentinelle.models import AgentEndpoint, APIKey, Event
    _DJANGO_AVAILABLE = True
except Exception:
    _DJANGO_AVAILABLE = False


if _DJANGO_AVAILABLE:

    @override_settings(AUTH_MODE='enforcing')
    class TestLoopAndSiemAPI(TestCase):
        """Django API tests for loop-check and SIEM export endpoints."""

        def setUp(self):
            self.client = APIClient()
            self.tenant_a = 'tenant-loop-siem-a'
            self.tenant_b = 'tenant-loop-siem-b'

            raw_a, hash_a, prefix_a = APIKey.generate_api_key(
                key_type=APIKey.KeyType.SERVICE,
            )
            APIKey.objects.create(
                tenant_id=self.tenant_a,
                name='siem-service-a',
                key_type=APIKey.KeyType.SERVICE,
                key_hash=hash_a,
                key_prefix=prefix_a,
            )
            self.service_key_a = raw_a

            raw_agent, agent_hash, agent_prefix = AgentEndpoint.generate_api_key()
            self.endpoint = AgentEndpoint.objects.create(
                tenant_id=self.tenant_a,
                agent_id='loop-agent-1',
                name='Loop Agent',
                agent_type=AgentEndpoint.AgentType.CUSTOM,
                api_key_hash=agent_hash,
                api_key_prefix=agent_prefix,
                status=AgentEndpoint.Status.ACTIVE,
            )
            self.agent_key_a = raw_agent

            now = dj_timezone.now()
            Event.objects.create(
                tenant_id=self.tenant_a,
                event_type=Event.EventType.TOOL_CALL,
                event_category=Event.Category.AUDIT,
                user_identifier='alice',
                payload={'tool': 'search', 'note': 'ok'},
                occurred_at=now - timedelta(hours=1),
            )
            Event.objects.create(
                tenant_id=self.tenant_a,
                event_type=Event.EventType.POLICY_VIOLATION,
                event_category=Event.Category.ALERT,
                user_identifier='bob|evil',
                payload={'reason': 'blocked\nnewline'},
                occurred_at=now - timedelta(minutes=10),
            )
            # Another tenant's event — must never be exported to tenant_a
            Event.objects.create(
                tenant_id=self.tenant_b,
                event_type=Event.EventType.SECURITY_THREAT,
                event_category=Event.Category.ALERT,
                user_identifier='mallory',
                payload={'secret': 'tenant-b-only'},
                occurred_at=now - timedelta(minutes=5),
            )

        def test_loop_check_requires_auth_when_enforcing(self):
            resp = self.client.post(
                '/api/zentinelle/v1/observability/loop-check',
                {'tool_calls': []},
                format='json',
            )
            self.assertIn(resp.status_code, (401, 403))

        def test_loop_check_with_agent_and_service_keys(self):
            payload = {
                'tool_calls': [
                    {'tool': 'db_query', 'args': {'sql': 'SELECT 1'}, 'status': 'ok'},
                    {'tool': 'db_query', 'args': {'sql': 'SELECT 1'}, 'status': 'ok'},
                    {'tool': 'db_query', 'args': {'sql': 'SELECT 1'}, 'status': 'ok'},
                    {'tool': 'db_query', 'args': {'sql': 'SELECT 1'}, 'status': 'ok'},
                ],
                'max_repeats': 4,
            }
            resp_agent = self.client.post(
                '/api/zentinelle/v1/observability/loop-check',
                payload,
                format='json',
                HTTP_X_ZENTINELLE_KEY=self.agent_key_a,
            )
            self.assertEqual(resp_agent.status_code, 200)
            self.assertTrue(resp_agent.data['is_loop'])
            self.assertEqual(resp_agent.data['recommended_action'], 'contain')

            resp_svc = self.client.post(
                '/api/zentinelle/v1/observability/loop-check',
                payload,
                format='json',
                HTTP_AUTHORIZATION=f'Bearer {self.service_key_a}',
            )
            self.assertEqual(resp_svc.status_code, 200)
            self.assertTrue(resp_svc.data['is_loop'])

        def test_loop_check_validates_payload(self):
            resp = self.client.post(
                '/api/zentinelle/v1/observability/loop-check',
                {'tool_calls': 'not-a-list'},
                format='json',
                HTTP_AUTHORIZATION=f'Bearer {self.service_key_a}',
            )
            self.assertEqual(resp.status_code, 400)

        def test_siem_export_requires_auth_when_enforcing(self):
            resp = self.client.get('/api/zentinelle/v1/observability/export/siem?format=ndjson')
            self.assertIn(resp.status_code, (401, 403))

        def test_siem_export_ndjson_tenant_isolated(self):
            resp = self.client.get(
                '/api/zentinelle/v1/observability/export/siem?format=ndjson&window_hours=24&limit=100',
                HTTP_AUTHORIZATION=f'Bearer {self.service_key_a}',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'application/x-ndjson; charset=utf-8')
            self.assertEqual(resp['X-Zentinelle-Export-Count'], '2')
            lines = [line for line in resp.content.decode('utf-8').splitlines() if line]
            self.assertEqual(len(lines), 2)
            records = [json.loads(line) for line in lines]
            self.assertTrue(all(r['tenant_id'] == self.tenant_a for r in records))
            self.assertNotIn('tenant-b-only', resp.content.decode('utf-8'))

        def test_siem_export_cef_bypasses_drf_format_negotiation(self):
            resp = self.client.get(
                '/api/zentinelle/v1/observability/export/siem?format=cef&window_hours=9999&limit=99999',
                HTTP_AUTHORIZATION=f'Bearer {self.service_key_a}',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'text/plain; charset=utf-8')
            self.assertEqual(resp['X-Zentinelle-Export-Count'], '2')
            lines = [line for line in resp.content.decode('utf-8').splitlines() if line]
            self.assertEqual(len(lines), 2)
            for line in lines:
                self.assertTrue(line.startswith('CEF:0|CalliopeAI|Zentinelle|1.0|'))
            self.assertNotIn('tenant-b-only', resp.content.decode('utf-8'))

        def test_siem_export_rejects_invalid_format(self):
            resp = self.client.get(
                '/api/zentinelle/v1/observability/export/siem?format=xml',
                HTTP_AUTHORIZATION=f'Bearer {self.service_key_a}',
            )
            self.assertEqual(resp.status_code, 400)
