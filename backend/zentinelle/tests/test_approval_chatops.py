"""Unit and Django API tests for Enterprise Approval Quorum, SLA & ChatOps (#586)."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from zentinelle.auth.roles import ROLE_VIEWER, assign_role, ensure_groups_exist
from zentinelle.services.approval_chatops import (
    build_pagerduty_approval_payload, build_slack_approval_payload,
    build_teams_approval_payload, dispatch_approval_notification,
    evaluate_approval_quorum)

User = get_user_model()

SAMPLE_APPROVAL = {
    'request_id': 'req-12345',
    'agent_id': 'deploy-agent-prod',
    'action': 'infra:terraform_apply',
    'policy_name': 'Prod Infra Change Control',
    'requester_id': 'user-alice',
    'reason': 'Applying VPC security group update',
    'expires_at': '2026-12-30T12:00:00Z',
    'required_quorum': 2,
    'severity': 'critical',
}


class EvaluateApprovalQuorumUnitTests(SimpleTestCase):
    """Pure-Python unit tests for evaluate_approval_quorum (no DB required)."""

    def test_quorum_met(self):
        result = evaluate_approval_quorum(
            [
                {'approver_id': 'bob', 'decision': 'approved'},
                {'approver_id': 'carol', 'decision': 'approved'},
            ],
            required_quorum=2,
            requester_id='alice',
        )
        self.assertEqual(result['status'], 'approved')
        self.assertEqual(result['approvals_received'], 2)
        self.assertEqual(result['approvals_required'], 2)
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(result['rejected_self_approvals'], 0)
        self.assertFalse(result['expired'])

    def test_pending_with_remaining(self):
        result = evaluate_approval_quorum(
            [{'approver_id': 'bob', 'decision': 'approved'}],
            required_quorum=3,
            requester_id='alice',
        )
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(result['approvals_received'], 1)
        self.assertEqual(result['approvals_required'], 3)
        self.assertEqual(result['remaining'], 2)
        self.assertFalse(result['expired'])

    def test_duplicate_approver_deduplication_latest_wins(self):
        # Same approver approving twice only counts once.
        res_dup = evaluate_approval_quorum(
            [
                {'approver_id': 'bob', 'decision': 'approved'},
                {'approver_id': 'bob', 'decision': 'approved'},
            ],
            required_quorum=2,
        )
        self.assertEqual(res_dup['status'], 'pending')
        self.assertEqual(res_dup['approvals_received'], 1)
        self.assertEqual(res_dup['remaining'], 1)

        # Latest timestamp per approver wins even if out of order.
        res_ts = evaluate_approval_quorum(
            [
                {
                    'approver_id': 'bob',
                    'decision': 'denied',
                    'decided_at': '2026-12-29T10:05:00Z',
                },
                {
                    'approver_id': 'bob',
                    'decision': 'approved',
                    'decided_at': '2026-12-29T10:00:00Z',
                },
            ],
            required_quorum=1,
            deny_overrides=True,
        )
        self.assertEqual(res_ts['status'], 'denied')
        self.assertEqual(res_ts['approvals_received'], 0)
        self.assertEqual(res_ts['denials_received'], 1)

    def test_self_approval_blocked_by_default(self):
        res_blocked = evaluate_approval_quorum(
            [{'approver_id': 'alice', 'decision': 'approved'}],
            required_quorum=1,
            requester_id='alice',
            allow_self_approve=False,
        )
        self.assertEqual(res_blocked['status'], 'pending')
        self.assertEqual(res_blocked['approvals_received'], 0)
        self.assertEqual(res_blocked['remaining'], 1)
        self.assertEqual(res_blocked['rejected_self_approvals'], 1)

        res_allowed = evaluate_approval_quorum(
            [{'approver_id': 'alice', 'decision': 'approved'}],
            required_quorum=1,
            requester_id='alice',
            allow_self_approve=True,
        )
        self.assertEqual(res_allowed['status'], 'approved')
        self.assertEqual(res_allowed['rejected_self_approvals'], 0)

    def test_deny_overrides(self):
        decisions = [
            {'approver_id': 'bob', 'decision': 'approved'},
            {'approver_id': 'carol', 'decision': 'approved'},
            {'approver_id': 'dave', 'decision': 'denied'},
        ]
        res_override = evaluate_approval_quorum(
            decisions,
            required_quorum=2,
            deny_overrides=True,
        )
        self.assertEqual(res_override['status'], 'denied')
        self.assertEqual(res_override['denials_received'], 1)

        res_no_override = evaluate_approval_quorum(
            decisions,
            required_quorum=2,
            deny_overrides=False,
        )
        self.assertEqual(res_no_override['status'], 'approved')

    def test_sla_expiry(self):
        now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
        res_expired = evaluate_approval_quorum(
            [{'approver_id': 'bob', 'decision': 'approved'}],
            required_quorum=2,
            expires_at='2026-12-29T11:59:59Z',
            now=now,
        )
        self.assertEqual(res_expired['status'], 'expired')
        self.assertTrue(res_expired['expired'])
        self.assertEqual(res_expired['remaining'], 1)

        res_not_expired = evaluate_approval_quorum(
            [{'approver_id': 'bob', 'decision': 'approved'}],
            required_quorum=2,
            expires_at='2026-12-29T12:05:00Z',
            now=now,
        )
        self.assertEqual(res_not_expired['status'], 'pending')
        self.assertFalse(res_not_expired['expired'])


class ChatOpsPayloadFormatterUnitTests(SimpleTestCase):
    """Pure-Python unit tests for Slack, Teams, and PagerDuty formatters."""

    def test_slack_block_kit_payload(self):
        payload = build_slack_approval_payload(
            SAMPLE_APPROVAL,
            console_url='https://console.zentinelle.ai/',
        )
        self.assertIn('blocks', payload)
        blocks = payload['blocks']
        types = [b['type'] for b in blocks]
        self.assertIn('header', types)
        self.assertIn('section', types)
        self.assertIn('context', types)
        self.assertIn('actions', types)

        section_fields = next(b['fields'] for b in blocks if b['type'] == 'section' and 'fields' in b)
        joined_fields = ' '.join(f['text'] for f in section_fields)
        self.assertIn('deploy-agent-prod', joined_fields)
        self.assertIn('infra:terraform_apply', joined_fields)
        self.assertIn('Prod Infra Change Control', joined_fields)
        self.assertIn('2026-12-30T12:00:00Z', joined_fields)

        actions_block = next(b for b in blocks if b['type'] == 'actions')
        self.assertEqual(
            actions_block['elements'][0]['url'],
            'https://console.zentinelle.ai/approvals',
        )

    def test_teams_adaptive_card_payload(self):
        payload = build_teams_approval_payload(
            SAMPLE_APPROVAL,
            console_url='https://console.zentinelle.ai',
        )
        self.assertEqual(payload['type'], 'message')
        self.assertEqual(len(payload['attachments']), 1)
        card = payload['attachments'][0]['content']
        self.assertEqual(card['type'], 'AdaptiveCard')
        self.assertEqual(card['version'], '1.4')

        fact_set = next(item for item in card['body'] if item['type'] == 'FactSet')
        facts_map = {f['title']: f['value'] for f in fact_set['facts']}
        self.assertEqual(facts_map['Agent'], 'deploy-agent-prod')
        self.assertEqual(facts_map['Action'], 'infra:terraform_apply')
        self.assertEqual(facts_map['Policy'], 'Prod Infra Change Control')

        self.assertEqual(card['actions'][0]['type'], 'Action.OpenUrl')
        self.assertEqual(card['actions'][0]['url'], 'https://console.zentinelle.ai/approvals')

    def test_pagerduty_events_v2_payload(self):
        payload = build_pagerduty_approval_payload(
            SAMPLE_APPROVAL,
            routing_key='pd-routing-key-xyz',
            console_url='https://console.zentinelle.ai',
        )
        self.assertEqual(payload['routing_key'], 'pd-routing-key-xyz')
        self.assertEqual(payload['event_action'], 'trigger')
        self.assertEqual(payload['dedup_key'], 'zentinelle-approval-req-12345')
        self.assertEqual(payload['payload']['severity'], 'critical')
        self.assertEqual(payload['payload']['source'], 'deploy-agent-prod')
        self.assertIn('infra:terraform_apply', payload['payload']['summary'])
        self.assertEqual(payload['payload']['custom_details']['policy'], 'Prod Infra Change Control')
        self.assertEqual(payload['links'][0]['href'], 'https://console.zentinelle.ai/approvals')


class DispatchApprovalNotificationSSRFTests(SimpleTestCase):
    """SSRF protection and fail-safe dispatch tests."""

    @patch('zentinelle.services.approval_chatops.httpx.post')
    def test_blocks_metadata_ip(self, mock_post):
        res = dispatch_approval_notification(
            'slack',
            'http://169.254.169.254/latest/meta-data/',
            SAMPLE_APPROVAL,
        )
        self.assertFalse(res['delivered'])
        self.assertIn('SSRF', res['error'])
        mock_post.assert_not_called()

    @patch('zentinelle.services.approval_chatops.httpx.post')
    def test_blocks_loopback_ip(self, mock_post):
        res = dispatch_approval_notification(
            'teams',
            'http://127.0.0.1:8080/webhook',
            SAMPLE_APPROVAL,
        )
        self.assertFalse(res['delivered'])
        self.assertIn('SSRF', res['error'])
        mock_post.assert_not_called()

    @patch('zentinelle.services.approval_chatops.httpx.post')
    def test_blocks_dot_local_and_dot_internal(self, mock_post):
        for bad_url in ('https://hooks.corp.local/abc', 'https://svc.cluster.internal/hook'):
            res = dispatch_approval_notification('slack', bad_url, SAMPLE_APPROVAL)
            self.assertFalse(res['delivered'])
            self.assertIn('SSRF', res['error'])
        mock_post.assert_not_called()

    @patch('zentinelle.services.approval_chatops.httpx.post')
    def test_delivers_to_safe_url(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_post.return_value = mock_resp

        res = dispatch_approval_notification(
            'slack',
            'https://hooks.slack.example/services/T000/B000/XXXX',
            SAMPLE_APPROVAL,
            console_url='https://console.zentinelle.ai',
        )
        self.assertTrue(res['delivered'])
        self.assertEqual(res['status_code'], 200)
        mock_post.assert_called_once()

    @patch('zentinelle.services.approval_chatops.httpx.post')
    def test_network_error_is_fail_safe(self, mock_post):
        mock_post.side_effect = httpx.ConnectError('Connection refused')
        res = dispatch_approval_notification(
            'pagerduty',
            'https://events.pagerduty.example/v2/enqueue',
            SAMPLE_APPROVAL,
            routing_key='rk-123',
        )
        self.assertFalse(res['delivered'])
        self.assertIn('Connection refused', res['error'])


class ApprovalChatOpsAPITests(TestCase):
    """Django API tests for preview and quorum evaluate endpoints."""

    def setUp(self):
        ensure_groups_exist()
        self.viewer = User.objects.create_user(username='chatops_viewer', password='pw')
        assign_role(self.viewer, ROLE_VIEWER)
        self.client = APIClient()

    @override_settings(AUTH_MODE='enforcing')
    def test_preview_endpoint_allows_viewer_and_validates_channel(self):
        # Unauthenticated rejected in enforcing mode.
        unauth = self.client.post(
            '/api/zentinelle/v1/approvals/chatops/preview',
            {'channel': 'slack', 'approval': SAMPLE_APPROVAL},
            format='json',
        )
        self.assertIn(unauth.status_code, (401, 403))

        self.client.force_authenticate(user=self.viewer)

        for channel, extra in (
            ('slack', {'console_url': 'https://console.zentinelle.ai'}),
            ('teams', {'console_url': 'https://console.zentinelle.ai'}),
            ('pagerduty', {'routing_key': 'rk-test', 'console_url': 'https://console.zentinelle.ai'}),
        ):
            resp = self.client.post(
                '/api/zentinelle/v1/approvals/chatops/preview',
                {'channel': channel, 'approval': SAMPLE_APPROVAL, **extra},
                format='json',
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data['channel'], channel)
            self.assertIsInstance(resp.data['payload'], dict)

        bad = self.client.post(
            '/api/zentinelle/v1/approvals/chatops/preview',
            {'channel': 'irc', 'approval': SAMPLE_APPROVAL},
            format='json',
        )
        self.assertEqual(bad.status_code, 400)

    @override_settings(AUTH_MODE='enforcing')
    def test_quorum_evaluate_endpoint(self):
        self.client.force_authenticate(user=self.viewer)

        resp = self.client.post(
            '/api/zentinelle/v1/approvals/quorum/evaluate',
            {
                'decisions': [
                    {'approver_id': 'alice', 'decision': 'approved'},
                    {'approver_id': 'bob', 'decision': 'approved'},
                ],
                'required_quorum': 2,
                'requester_id': 'alice',
                'allow_self_approve': False,
            },
            format='json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['status'], 'pending')
        self.assertEqual(resp.data['approvals_received'], 1)
        self.assertEqual(resp.data['remaining'], 1)
        self.assertEqual(resp.data['rejected_self_approvals'], 1)

        bad = self.client.post(
            '/api/zentinelle/v1/approvals/quorum/evaluate',
            {'decisions': 'not-a-list'},
            format='json',
        )
        self.assertEqual(bad.status_code, 400)
