"""Tests for server-side tool containment (#579) and cryptographic delegation tokens (#581)."""
import time

from django.test import TestCase
from rest_framework.test import APIClient

from zentinelle.models import AgentEndpoint, Policy
from zentinelle.services.evaluators.agent_delegation import \
    AgentDelegationEvaluator
from zentinelle.services.policy_engine import PolicyEngine
from zentinelle.utils.delegation_tokens import (DelegationTokenError,
                                                issue_delegation_token,
                                                verify_delegation_token)

TENANT_A = '00000000-0000-0000-0000-000000000001'
TENANT_B = '00000000-0000-0000-0000-000000000002'


class DelegationTokenUtilsTest(TestCase):
    """Unit tests for issue_delegation_token and verify_delegation_token."""

    def test_issue_and_verify_valid_token(self):
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
            child_agent_id='agent-child',
            parent_trust_level='trusted',
            max_depth=3,
            delegation_chain=['agent-root'],
            allowed_tools=['read_file', 'search_*'],
            ttl_seconds=300,
        )
        claims = verify_delegation_token(token, expected_tenant_id=TENANT_A)
        self.assertEqual(claims['tenant_id'], TENANT_A)
        self.assertEqual(claims['parent_agent_id'], 'agent-parent')
        self.assertEqual(claims['child_agent_id'], 'agent-child')
        self.assertEqual(claims['parent_trust_level'], 'trusted')
        self.assertEqual(claims['delegation_depth'], 2)
        self.assertEqual(claims['max_depth'], 3)
        self.assertEqual(claims['delegation_chain'], ['agent-root'])
        self.assertEqual(claims['allowed_tools'], ['read_file', 'search_*'])
        self.assertGreater(claims['exp'], time.time())

    def test_verify_rejects_expired_token(self):
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
            ttl_seconds=0.01,
        )
        time.sleep(0.05)
        with self.assertRaises(DelegationTokenError) as ctx:
            verify_delegation_token(token, expected_tenant_id=TENANT_A)
        self.assertIn('expired', str(ctx.exception).lower())

    def test_verify_rejects_tampered_token(self):
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
        )
        parts = token.split(':')
        # Flip a character in the signed payload segment.
        payload = parts[0]
        tampered_char = 'A' if payload[0] != 'A' else 'B'
        parts[0] = tampered_char + payload[1:]
        tampered = ':'.join(parts)

        with self.assertRaises(DelegationTokenError) as ctx:
            verify_delegation_token(tampered, expected_tenant_id=TENANT_A)
        self.assertIn('invalid', str(ctx.exception).lower())

    def test_verify_rejects_wrong_tenant(self):
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
        )
        with self.assertRaises(DelegationTokenError) as ctx:
            verify_delegation_token(token, expected_tenant_id=TENANT_B)
        self.assertIn('tenant', str(ctx.exception).lower())

    def test_issue_rejects_invalid_parameters(self):
        with self.assertRaises(DelegationTokenError):
            issue_delegation_token(
                tenant_id=TENANT_A,
                parent_agent_id='agent-parent',
                parent_trust_level='superadmin',
            )
        with self.assertRaises(DelegationTokenError):
            issue_delegation_token(
                tenant_id=TENANT_A,
                parent_agent_id='agent-parent',
                ttl_seconds=0,
            )


class ContainmentEnforcementTest(TestCase):
    """Server-side enforcement of contain_tools in PolicyEngine (#579)."""

    def setUp(self):
        self.full_key, key_hash, key_prefix = AgentEndpoint.generate_api_key()
        self.endpoint = AgentEndpoint.objects.create(
            tenant_id=TENANT_A,
            agent_id='contained-agent',
            name='Contained Agent',
            api_key_hash=key_hash,
            api_key_prefix=key_prefix,
            metadata={
                'containment': {
                    'denied_tools': ['shell', 'aws:*', 'db_drop_*'],
                },
            },
        )
        self.engine = PolicyEngine()
        self.client = APIClient()

    def test_exact_denied_tool_blocked_fail_closed(self):
        result = self.engine.evaluate(
            self.endpoint,
            'tool_call',
            context={'tool': 'shell'},
        )
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "Tool 'shell' is denied by active agent containment")
        self.assertEqual(result.enforcement['action'], 'block')

    def test_glob_denied_tool_blocked_via_tool_name(self):
        result = self.engine.evaluate(
            self.endpoint,
            'tool_call',
            context={'tool_name': 'aws:s3:delete_bucket'},
        )
        self.assertFalse(result.allowed)
        self.assertEqual(
            result.reason,
            "Tool 'aws:s3:delete_bucket' is denied by active agent containment",
        )
        self.assertEqual(result.enforcement['action'], 'block')

    def test_uncontained_tool_is_allowed(self):
        result = self.engine.evaluate(
            self.endpoint,
            'tool_call',
            context={'tool': 'read_file'},
        )
        self.assertTrue(result.allowed)

    def test_inactive_containment_does_not_block(self):
        self.endpoint.metadata = {
            'containment': {
                'active': False,
                'denied_tools': ['shell'],
            },
        }
        self.endpoint.save(update_fields=['metadata'])
        result = self.engine.evaluate(
            self.endpoint,
            'tool_call',
            context={'tool': 'shell'},
        )
        self.assertTrue(result.allowed)

    def test_evaluate_api_enforces_containment(self):
        response = self.client.post(
            '/api/zentinelle/v1/evaluate',
            {
                'action': 'tool_call',
                'context': {'tool': 'db_drop_table'},
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.full_key,
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body['allowed'])
        self.assertEqual(body['decision'], 'deny')
        self.assertEqual(
            body['reason'],
            "Tool 'db_drop_table' is denied by active agent containment",
        )
        self.assertEqual(body['enforcement']['action'], 'block')


class AgentDelegationEvaluatorTest(TestCase):
    """Tests for AgentDelegationEvaluator with cryptographic delegation tokens."""

    def setUp(self):
        self.evaluator = AgentDelegationEvaluator()
        self.policy = Policy.objects.create(
            tenant_id=TENANT_A,
            name='Delegation Guard',
            policy_type=Policy.PolicyType.AGENT_DELEGATION,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enforcement=Policy.Enforcement.ENFORCE,
            config={
                'max_delegation_depth': 3,
                'require_signed_delegation_token': True,
                'child_cannot_exceed_parent_trust': True,
            },
        )

    def test_valid_token_passes_and_overrides_spoofed_context(self):
        # Token signed with restricted trust; caller tries to spoof root trust.
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
            child_agent_id='agent-child',
            parent_trust_level='restricted',
            max_depth=3,
            allowed_tools=['read_file'],
        )
        # Claiming 'trusted' must fail because signed token says parent is 'restricted'.
        denied = self.evaluator.evaluate(
            self.policy,
            'tool_call',
            None,
            {
                '_tenant_id': TENANT_A,
                '_agent_id': 'agent-child',
                'parent_agent_id': 'agent-parent',
                'parent_trust_level': 'root',  # spoofed!
                'requested_trust_level': 'trusted',
                'delegation_token': token,
                'tool': 'read_file',
            },
        )
        self.assertFalse(denied.passed)
        self.assertIn('restricted', denied.message)

        # Claiming 'restricted' with an allowed tool passes.
        allowed = self.evaluator.evaluate(
            self.policy,
            'tool_call',
            None,
            {
                '_tenant_id': TENANT_A,
                '_agent_id': 'agent-child',
                'parent_agent_id': 'agent-parent',
                'requested_trust_level': 'restricted',
                'delegation_token': token,
                'tool': 'read_file',
            },
        )
        self.assertTrue(allowed.passed)

    def test_token_allowed_tools_enforced(self):
        token = issue_delegation_token(
            tenant_id=TENANT_A,
            parent_agent_id='agent-parent',
            parent_trust_level='standard',
            allowed_tools=['read_*'],
        )
        blocked = self.evaluator.evaluate(
            self.policy,
            'tool_call',
            None,
            {
                '_tenant_id': TENANT_A,
                'parent_agent_id': 'agent-parent',
                'requested_trust_level': 'standard',
                'delegation_token': token,
                'tool': 'write_file',
            },
        )
        self.assertFalse(blocked.passed)
        self.assertIn('allowed_tools', blocked.message)

    def test_wrong_tenant_token_rejected(self):
        token = issue_delegation_token(
            tenant_id=TENANT_B,
            parent_agent_id='agent-parent',
        )
        result = self.evaluator.evaluate(
            self.policy,
            'tool_call',
            None,
            {
                '_tenant_id': TENANT_A,
                'parent_agent_id': 'agent-parent',
                'delegation_token': token,
            },
        )
        self.assertFalse(result.passed)
        self.assertIn('tenant', result.message.lower())

    def test_missing_token_rejected_when_required(self):
        result = self.evaluator.evaluate(
            self.policy,
            'tool_call',
            None,
            {
                '_tenant_id': TENANT_A,
                'parent_agent_id': 'agent-parent',
            },
        )
        self.assertFalse(result.passed)
        self.assertIn('No token provided', result.message)


class DelegationIssueAPITest(TestCase):
    """Tests for POST /api/zentinelle/v1/delegation/issue (#581)."""

    def setUp(self):
        self.client = APIClient()
        self.parent_key, parent_hash, parent_prefix = AgentEndpoint.generate_api_key()
        self.parent = AgentEndpoint.objects.create(
            tenant_id=TENANT_A,
            agent_id='agent-parent',
            name='Parent Agent',
            api_key_hash=parent_hash,
            api_key_prefix=parent_prefix,
            metadata={
                'trust_level': 'trusted',
                'max_delegation_depth': 2,
                'allowed_tools': ['read_file', 'search_*'],
            },
        )

        self.child_key, child_hash, child_prefix = AgentEndpoint.generate_api_key()
        self.child = AgentEndpoint.objects.create(
            tenant_id=TENANT_A,
            agent_id='agent-child',
            name='Child Agent',
            api_key_hash=child_hash,
            api_key_prefix=child_prefix,
            metadata={
                'trust_level': 'root',  # even with higher metadata, chained token attenuates it
                'max_delegation_depth': 5,
            },
        )

    def test_unauthenticated_rejected(self):
        response = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {'child_agent_id': 'agent-child'},
            format='json',
        )
        self.assertIn(response.status_code, (401, 403))

    def test_parent_issues_attenuated_token(self):
        response = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-child',
                'trust_level': 'standard',
                'max_depth': 2,
                'allowed_tools': ['read_file'],
                'ttl_seconds': 120,
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.parent_key,
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data['parent_agent_id'], 'agent-parent')
        self.assertEqual(data['child_agent_id'], 'agent-child')
        self.assertEqual(data['parent_trust_level'], 'standard')
        self.assertEqual(data['delegation_depth'], 1)
        self.assertEqual(data['max_depth'], 2)
        self.assertEqual(data['allowed_tools'], ['read_file'])

        claims = verify_delegation_token(data['delegation_token'], expected_tenant_id=TENANT_A)
        self.assertEqual(claims['parent_agent_id'], 'agent-parent')
        self.assertEqual(claims['child_agent_id'], 'agent-child')
        self.assertEqual(claims['parent_trust_level'], 'standard')

    def test_cannot_exceed_parent_trust_level(self):
        response = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-child',
                'trust_level': 'root',
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.parent_key,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn('trust_level', response.json()['error'])

    def test_cannot_exceed_parent_max_depth(self):
        response = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-child',
                'max_depth': 4,
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.parent_key,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn('max_depth', response.json()['error'])

    def test_chained_delegation_enforces_attenuation_and_depth(self):
        first = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-child',
                'trust_level': 'standard',
                'max_depth': 2,
                'allowed_tools': ['read_file'],
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.parent_key,
        )
        self.assertEqual(first.status_code, 201)
        parent_token = first.json()['delegation_token']

        # Child cannot escalate trust level back to 'trusted' despite higher endpoint metadata.
        escalated = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-grandchild',
                'parent_token': parent_token,
                'trust_level': 'trusted',
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.child_key,
        )
        self.assertEqual(escalated.status_code, 403)

        # Child cannot expand allowed_tools beyond parent's token.
        expanded = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-grandchild',
                'parent_token': parent_token,
                'allowed_tools': ['read_file', 'shell'],
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.child_key,
        )
        self.assertEqual(expanded.status_code, 403)

        # Valid attenuated grandchild token succeeds at depth 2.
        second = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-grandchild',
                'parent_token': parent_token,
                'trust_level': 'restricted',
                'allowed_tools': ['read_file'],
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.child_key,
        )
        self.assertEqual(second.status_code, 201)
        second_data = second.json()
        self.assertEqual(second_data['delegation_depth'], 2)
        self.assertEqual(second_data['delegation_chain'], ['agent-parent'])
        self.assertEqual(second_data['parent_trust_level'], 'restricted')

    def test_cannot_delegate_contained_tool(self):
        self.parent.metadata = {
            **self.parent.metadata,
            'containment': {'denied_tools': ['read_file']},
        }
        self.parent.save(update_fields=['metadata'])
        response = self.client.post(
            '/api/zentinelle/v1/delegation/issue',
            {
                'child_agent_id': 'agent-child',
                'allowed_tools': ['read_file'],
            },
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.parent_key,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn('contained', response.json()['error'])
