"""Durable owner lookup and duplicate hold prevention for reconnecting clients."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from django.db import close_old_connections
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.roles import ROLE_OPERATOR
from zentinelle.models import AgentEndpoint, ApprovalRequest, Policy
from zentinelle.tests.test_agent_host import (TENANT, AgentHostTestCase,
                                              host_tool_call)


class ApprovalRecoveryTests(AgentHostTestCase):
    def setUp(self):
        super().setUp()
        self.require_approval_for('Bash')
        self.body = host_tool_call()
        self.held_id = self.evaluate(self.body).json()['approval']['request_id']

    def lookup(self, body=None, key=None):
        return self.as_agent(key or self.key).post(
            reverse('zentinelle:approval-request-lookup'), body or self.body, format='json')

    def test_reconnect_reads_exact_request_without_evaluation_or_token(self):
        with patch('zentinelle.services.policy_engine.PolicyEngine.evaluate', side_effect=AssertionError('Read must not evaluate')):
            response = self.lookup()
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(response.json()['request']['request_id'], self.held_id)
        self.assertEqual(set(response.json()['request']), {'request_id', 'status', 'expires_at'})
        self.assertEqual(ApprovalRequest.objects.filter(tenant_id=TENANT).count(), 1)
        operator = self.as_portal('recovery-approver', ROLE_OPERATOR)
        self.assertEqual(self.decide(operator, self.held_id, 'approve').status_code, 200)
        self.assertEqual(self.lookup().json()['request']['status'], 'approved')
        self.assertNotIn('approval_token', str(self.lookup().json()))
        token = self.poll(self.held_id).json()['approval_token']
        self.assertEqual(self.evaluate(host_tool_call(approval_token=token)).json()['decision'], 'allow')
        self.assertIsNone(self.lookup().json()['request'])
        self.assertEqual(self.evaluate(host_tool_call(approval_token=token)).json()['decision'], 'deny')

    def test_repeated_evaluation_reuses_pending_then_denied_without_renewing(self):
        prior = ApprovalRequest.objects.get(tenant_id=TENANT, pk=self.held_id)
        again = self.evaluate(self.body).json()
        self.assertEqual(again['approval']['request_id'], self.held_id)
        self.assertEqual(ApprovalRequest.objects.get(tenant_id=TENANT, pk=self.held_id).expires_at, prior.expires_at)
        operator = self.as_portal('recovery-denier', ROLE_OPERATOR)
        self.decide(operator, self.held_id, 'deny')
        self.assertEqual(self.lookup().json()['request']['status'], 'denied')
        again = self.evaluate(self.body).json()
        self.assertEqual(again['approval']['request_id'], self.held_id)
        self.assertEqual(again['decision'], 'deny')
        self.assertEqual(ApprovalRequest.objects.filter(tenant_id=TENANT).count(), 1)

    def test_expired_request_is_not_recovered_or_renewed(self):
        ApprovalRequest.objects.filter(tenant_id=TENANT, pk=self.held_id).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertIsNone(self.lookup().json()['request'])
        self.assertNotEqual(self.evaluate(self.body).json()['approval']['request_id'], self.held_id)

    def test_lookup_cannot_cross_tenant_endpoint_subject_or_semantic_context(self):
        for agent, tenant in [('sibling', TENANT), ('foreign', 'foreign-tenant')]:
            _, key = self.make_endpoint(agent, AgentEndpoint.AgentType.AGENT_HOST, tenant_id=tenant)
            self.assertIsNone(self.lookup(key=key).json()['request'])
        for body in [host_tool_call(session_id='different'), {**self.body, 'user_id': 'other-user'},
                     host_tool_call(tool_input={'command': 'changed'}), host_tool_call(extra='changed')]:
            self.assertIsNone(self.lookup(body).json()['request'])
        url = reverse('zentinelle:approval-request-lookup')
        self.assertEqual(APIClient().post(url, self.body, format='json').status_code, 401)
        self.assertEqual(self.lookup({**self.body, 'agent_id': 'another'}).status_code, 403)
        self.assertEqual(self.lookup({**self.body, 'authority': {'tenant_id': 'another'}}).status_code, 400)

    def test_lookup_matches_normalization_and_trusted_authority(self):
        body = host_tool_call(input='aliased input', authority={'workload_id': 'reviewed-run'})
        held = self.evaluate(body).json()['approval']['request_id']
        self.assertEqual(self.lookup(body).json()['request']['request_id'], held)
        same = host_tool_call(input='aliased input', authority={'workload_id': 'reviewed-run'}, trace_id='changed', _tenant_id='forged')
        self.assertEqual(self.lookup(same).json()['request']['request_id'], held)

    def test_cykick_native_delegation_context_recovers_exact_plan(self):
        Policy.objects.create(tenant_id=TENANT, name='Delegation review',
                              policy_type=Policy.PolicyType.AGENT_DELEGATION,
                              action='require_approval', config={'max_delegation_depth': 0})
        body = {'action': 'agent:delegate', 'context': {
            'context_digest': 'a'*64, 'run_id': '12345678-1234-4234-9234-123456789012',
            'placement': 'local', 'delegation_depth': 1, 'delegation_chain': [],
            'is_external_call': False, 'tools': ['read_file'], 'paths': ['docs'],
            'agents': ['worker'], 'estimated_tokens': 100, 'estimated_cost_usd': .01}}
        reply = self.evaluate(body).json()
        self.assertEqual(reply['decision'], 'ask', reply)
        recovered = self.lookup(body).json()['request']
        self.assertEqual(recovered['request_id'], reply['approval']['request_id'])
        changed = {**body, 'context': {**body['context'], 'paths': ['another-project']}}
        self.assertIsNone(self.lookup(changed).json()['request'])
        operator = self.as_portal('delegation-approver', ROLE_OPERATOR)
        self.assertEqual(self.decide(operator, recovered['request_id'], 'approve').status_code, 200)
        token = self.poll(recovered['request_id']).json()['approval_token']
        authorized = {**body, 'context': {**body['context'], 'approval_token': token}}
        self.assertEqual(self.evaluate(authorized).json()['decision'], 'allow')
        count = ApprovalRequest.objects.filter(tenant_id=TENANT).count()
        self.assertEqual(self.evaluate(authorized).json()['decision'], 'deny')
        self.assertEqual(ApprovalRequest.objects.filter(tenant_id=TENANT).count(), count)
        self.assertIsNone(self.lookup(body).json()['request'])


class ConcurrentApprovalRecoveryTests(TransactionTestCase):
    def test_concurrent_first_requests_share_one_durable_hold(self):
        from zentinelle.services.approvals import open_approval_request

        endpoint, _ = AgentHostTestCase.make_endpoint('concurrent-host', AgentEndpoint.AgentType.AGENT_HOST)
        ready = Barrier(2)

        def create():
            close_old_connections()
            try:
                ready.wait(timeout=10)
                result = SimpleNamespace(context={'_approval_digest': 'a'*64}, reason='Review required')
                held, _ = open_approval_request(endpoint=endpoint, action='agent:delegate', user_id='user-1', result=result, trace_id='test')
                return held.pk, held.expires_at
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [job.result(timeout=20) for job in [pool.submit(create), pool.submit(create)]]
        self.assertEqual(first, second)
        self.assertEqual(ApprovalRequest.objects.filter(tenant_id=TENANT, endpoint_id_ext=str(endpoint.pk)).count(), 1)
