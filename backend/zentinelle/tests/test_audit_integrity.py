"""Tests for WORM audit hash-chain checkpoints and GDPR DSAR subject export (#588)."""
import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.roles import (ROLE_OPERATOR, ROLE_VIEWER, assign_role,
                                   ensure_groups_exist)
from zentinelle.models import AuditLog, Event, UsageMetric
from zentinelle.services.audit_integrity import (GENESIS_HASH,
                                                 build_hash_chain,
                                                 build_worm_checkpoint,
                                                 compute_entry_hash,
                                                 verify_hash_chain,
                                                 verify_worm_checkpoint)
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase)

User = get_user_model()


# ---------------------------------------------------------------------------
# Pure-Python unit tests (DB-free)
# ---------------------------------------------------------------------------


def test_build_and_verify_hash_chain_valid():
    entries = [
        {'id': 'e1', 'action': 'create', 'resource': 'policy-1'},
        {'id': 'e2', 'action': 'update', 'resource': 'policy-1'},
        {'id': 'e3', 'action': 'delete', 'resource': 'policy-1'},
    ]
    chained = build_hash_chain(entries)
    assert len(chained) == 3
    assert chained[0]['prev_hash'] == GENESIS_HASH
    assert chained[1]['prev_hash'] == chained[0]['entry_hash']
    assert chained[2]['prev_hash'] == chained[1]['entry_hash']
    assert chained[0]['entry_hash'] == compute_entry_hash(entries[0], GENESIS_HASH)

    result = verify_hash_chain(chained)
    assert result == {
        'valid': True,
        'checked_count': 3,
        'first_broken_index': None,
        'reason': None,
        'head_hash': chained[-1]['entry_hash'],
    }


def test_verify_hash_chain_empty():
    result = verify_hash_chain([])
    assert result == {
        'valid': True,
        'checked_count': 0,
        'first_broken_index': None,
        'reason': None,
        'head_hash': GENESIS_HASH,
    }


def test_verify_hash_chain_detects_tampered_payload():
    entries = [
        {'id': 'e1', 'action': 'create'},
        {'id': 'e2', 'action': 'update'},
        {'id': 'e3', 'action': 'delete'},
    ]
    chained = build_hash_chain(entries)
    chained[1]['action'] = 'tampered'

    result = verify_hash_chain(chained)
    assert result['valid'] is False
    assert result['first_broken_index'] == 1
    assert 'entry_hash mismatch' in result['reason']


def test_verify_hash_chain_detects_broken_prev_hash():
    entries = [
        {'id': 'e1', 'action': 'create'},
        {'id': 'e2', 'action': 'update'},
        {'id': 'e3', 'action': 'delete'},
    ]
    chained = build_hash_chain(entries)
    chained[2]['prev_hash'] = 'f' * 64

    result = verify_hash_chain(chained)
    assert result['valid'] is False
    assert result['first_broken_index'] == 2
    assert 'prev_hash mismatch' in result['reason']


def test_worm_checkpoint_sign_and_verify():
    entries = [
        {'id': 'e1', 'action': 'create'},
        {'id': 'e2', 'action': 'update'},
    ]
    secret = 'test-worm-signing-secret'
    checkpoint = build_worm_checkpoint(
        'tenant-123',
        entries,
        secret=secret,
        window_days=30,
    )
    assert checkpoint['schema'] == 'zentinelle.worm.checkpoint.v1'
    assert checkpoint['tenant_id'] == 'tenant-123'
    assert checkpoint['entry_count'] == 2
    assert checkpoint['algorithm'] == 'HMAC-SHA256'
    assert checkpoint['chain_valid'] is True
    assert verify_worm_checkpoint(checkpoint, secret=secret) is True

    # Tampered payload must be rejected
    tampered = dict(checkpoint)
    tampered['entry_count'] = 999
    assert verify_worm_checkpoint(tampered, secret=secret) is False

    # Wrong secret must be rejected
    assert verify_worm_checkpoint(checkpoint, secret='wrong-secret') is False

    # Tampered signature must be rejected
    bad_sig = dict(checkpoint)
    bad_sig['signature'] = '0' * 64
    assert verify_worm_checkpoint(bad_sig, secret=secret) is False


# ---------------------------------------------------------------------------
# Django API tests
# ---------------------------------------------------------------------------


@override_settings(AUTH_MODE='local', SECRET_KEY='unit-test-secret-key')
class AuditIntegrityAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        ensure_groups_exist()

        self.viewer = User.objects.create_user(
            username='viewer-audit-integrity',
            email='viewer-audit-integrity@example.com',
            password='password123',
        )
        assign_role(self.viewer, ROLE_VIEWER)
        self.viewer.tenant_id = TENANT_A

        self.operator = User.objects.create_user(
            username='operator-audit-integrity',
            email='operator-audit-integrity@example.com',
            password='password123',
        )
        assign_role(self.operator, ROLE_OPERATOR)
        self.operator.tenant_id = TENANT_A

        self.checkpoint_url = reverse('zentinelle:compliance-worm-checkpoint')
        self.dsar_url = reverse('zentinelle:compliance-dsar')

    def _client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_worm_checkpoint_viewer_allowed_and_tenant_isolated(self):
        baseline_a = AuditLog.objects.filter(tenant_id=TENANT_A).count()
        AuditLog.log(
            tenant_id=TENANT_A,
            action=AuditLog.Action.CREATE,
            resource_type='policy',
            resource_id='pol-a1',
            ext_user_id='alice',
        )
        AuditLog.log(
            tenant_id=TENANT_A,
            action=AuditLog.Action.UPDATE,
            resource_type='policy',
            resource_id='pol-a1',
            ext_user_id='alice',
        )
        AuditLog.log(
            tenant_id=TENANT_B,
            action=AuditLog.Action.CREATE,
            resource_type='policy',
            resource_id='pol-b1',
            ext_user_id='bob',
        )

        client = self._client_for(self.viewer)
        resp = client.get(f'{self.checkpoint_url}?window_days=999')
        assert resp.status_code == 200
        body = resp.json()
        assert body['tenant_id'] == TENANT_A
        assert body['window_days'] == 365
        assert body['entry_count'] == baseline_a + 2
        assert body['chain_valid'] is True
        assert verify_worm_checkpoint(body, secret='unit-test-secret-key') is True

    def test_worm_checkpoint_clamps_minimum_window_days(self):
        client = self._client_for(self.viewer)
        resp = client.get(f'{self.checkpoint_url}?window_days=0')
        assert resp.status_code == 200
        assert resp.json()['window_days'] == 1

    def test_dsar_missing_user_id_returns_400(self):
        client = self._client_for(self.operator)
        resp = client.get(self.dsar_url)
        assert resp.status_code == 400

    def test_dsar_viewer_forbidden_403(self):
        client = self._client_for(self.viewer)
        resp = client.get(f'{self.dsar_url}?user_id=alice')
        assert resp.status_code == 403

    def test_dsar_operator_export_and_tenant_isolation(self):
        now = timezone.now()
        Event.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            user_identifier='alice@example.com',
            event_type='ai_request',
            event_category=Event.Category.AUDIT,
            payload={'prompt_tokens': 12},
            occurred_at=now,
        )
        Event.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            user_identifier='alice@example.com',
            event_type='ai_request',
            event_category=Event.Category.AUDIT,
            payload={'prompt_tokens': 99},
            occurred_at=now,
        )
        UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_TOTAL_TOKENS,
            value=Decimal('42.000000'),
            unit='tokens',
            user_identifier='alice@example.com',
            occurred_at=now,
        )
        UsageMetric.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_TOTAL_TOKENS,
            value=Decimal('999.000000'),
            unit='tokens',
            user_identifier='alice@example.com',
            occurred_at=now,
        )
        AuditLog.log(
            tenant_id=TENANT_A,
            action=AuditLog.Action.ACCESS,
            resource_type='policy',
            resource_id='pol-a',
            ext_user_id='alice@example.com',
        )
        AuditLog.log(
            tenant_id=TENANT_B,
            action=AuditLog.Action.ACCESS,
            resource_type='policy',
            resource_id='pol-b',
            ext_user_id='alice@example.com',
        )

        client = self._client_for(self.operator)
        resp = client.get(f'{self.dsar_url}?user_id=alice@example.com')
        assert resp.status_code == 200
        bundle = resp.json()
        assert bundle['schema'] == 'zentinelle.gdpr.dsar.v1'
        assert bundle['tenant_id'] == TENANT_A
        assert bundle['subject_id'] == 'alice@example.com'
        assert bundle['counts'] == {
            'events': 1,
            'usage_metrics': 1,
            'audit_logs': 1,
            'total': 3,
        }
        assert all(r['tenant_id'] == TENANT_A for r in bundle['records']['events'])
        assert all(r['tenant_id'] == TENANT_A for r in bundle['records']['usage_metrics'])
        assert all(r['tenant_id'] == TENANT_A for r in bundle['records']['audit_logs'])

        # Download mode sets Content-Disposition attachment header
        dl_resp = client.get(f'{self.dsar_url}?user_id=alice@example.com&download=1')
        assert dl_resp.status_code == 200
        assert 'attachment; filename="zentinelle-dsar-alice_example.com.json"' == dl_resp['Content-Disposition']
        parsed = json.loads(dl_resp.content.decode('utf-8'))
        assert parsed['schema'] == 'zentinelle.gdpr.dsar.v1'
        assert parsed['counts']['total'] == 3
