"""Tests for Policy-as-Code GitOps manifest export, diff, apply & shadow simulator (#589)."""
import json

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from zentinelle.auth.roles import (ROLE_OPERATOR, ROLE_VIEWER, assign_role,
                                   ensure_groups_exist)
from zentinelle.models import Policy
from zentinelle.services.policy_gitops import (PolicyManifestError,
                                               compute_manifest_diff,
                                               normalize_policy_spec,
                                               parse_manifest_text,
                                               render_manifest_yaml)
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase)

User = get_user_model()


# ---------------------------------------------------------------------------
# Pure-Python unit tests (DB-free)
# ---------------------------------------------------------------------------


def test_normalize_policy_spec_defaults_and_validation():
    spec = normalize_policy_spec(
        {
            'name': '  Model Allowlist  ',
            'policy_type': 'model_restriction',
            'config': {'allowed_models': ['claude-3-7-sonnet']},
        },
        valid_types={'model_restriction', 'tool_permission'},
        valid_enforcements={'enforce', 'audit', 'disabled'},
    )
    assert spec == {
        'name': 'Model Allowlist',
        'policy_type': 'model_restriction',
        'enforcement': 'enforce',
        'scope_type': 'organization',
        'priority': 0,
        'enabled': True,
        'config': {'allowed_models': ['claude-3-7-sonnet']},
        'description': '',
    }

    with pytest.raises(PolicyManifestError):
        normalize_policy_spec({'policy_type': 'model_restriction'})

    with pytest.raises(PolicyManifestError):
        normalize_policy_spec(
            {'name': 'Bad Type', 'policy_type': 'unknown_type'},
            valid_types={'model_restriction'},
        )

    with pytest.raises(PolicyManifestError):
        normalize_policy_spec(
            {'name': 'Bad Mode', 'policy_type': 'model_restriction', 'enforcement': 'warn'},
            valid_types={'model_restriction'},
            valid_enforcements={'enforce', 'audit', 'disabled'},
        )

    with pytest.raises(PolicyManifestError):
        normalize_policy_spec(
            {'name': 'Bool Priority', 'policy_type': 'model_restriction', 'priority': True},
            valid_types={'model_restriction'},
        )


def test_compute_manifest_diff_create_update_unchanged_orphan():
    valid_types = {'model_restriction', 'tool_permission', 'rate_limit'}
    existing = {
        'Keep Policy': {
            'name': 'Keep Policy',
            'policy_type': 'rate_limit',
            'enforcement': 'enforce',
            'scope_type': 'organization',
            'priority': 10,
            'enabled': True,
            'config': {'requests_per_minute': 60},
            'description': 'steady',
        },
        'Update Policy': {
            'name': 'Update Policy',
            'policy_type': 'model_restriction',
            'enforcement': 'audit',
            'scope_type': 'organization',
            'priority': 5,
            'enabled': True,
            'config': {'allowed_models': ['gpt-4o']},
            'description': 'old',
        },
        'Orphan Policy': {
            'name': 'Orphan Policy',
            'policy_type': 'tool_permission',
            'enforcement': 'enforce',
            'scope_type': 'organization',
            'priority': 1,
            'enabled': True,
            'config': {'denied_tools': ['shell']},
            'description': '',
        },
    }
    desired = [
        {
            'name': 'Update Policy',
            'policy_type': 'model_restriction',
            'enforcement': 'enforce',
            'priority': 20,
            'config': {'allowed_models': ['claude-3-7-sonnet']},
            'description': 'new',
        },
        {
            'name': 'Keep Policy',
            'policy_type': 'rate_limit',
            'priority': 10,
            'config': {'requests_per_minute': 60},
            'description': 'steady',
        },
        {
            'name': 'Create Policy',
            'policy_type': 'tool_permission',
            'config': {'denied_tools': ['delete_file']},
        },
    ]

    diff = compute_manifest_diff(existing, desired, valid_types=valid_types)
    assert [c['name'] for c in diff['create']] == ['Create Policy']
    assert diff['unchanged'] == ['Keep Policy']
    assert diff['orphan'] == ['Orphan Policy']
    assert len(diff['update']) == 1
    upd = diff['update'][0]
    assert upd['name'] == 'Update Policy'
    assert upd['changes']['enforcement'] == {'before': 'audit', 'after': 'enforce'}
    assert upd['changes']['priority'] == {'before': 5, 'after': 20}
    assert upd['changes']['config'] == {
        'before': {'allowed_models': ['gpt-4o']},
        'after': {'allowed_models': ['claude-3-7-sonnet']},
    }
    assert upd['changes']['description'] == {'before': 'old', 'after': 'new'}


def test_manifest_yaml_and_json_round_trip():
    manifest = {
        'version': '1',
        'tenant_id': 'tenant-1',
        'policies': [
            {
                'name': 'Alpha Policy',
                'policy_type': 'model_restriction',
                'enforcement': 'enforce',
                'scope_type': 'organization',
                'priority': 10,
                'enabled': True,
                'config': {'allowed_models': ['claude-3-7-sonnet']},
                'description': 'Allow Claude only',
            },
        ],
    }

    yaml_text = render_manifest_yaml(manifest)
    assert parse_manifest_text(yaml_text) == manifest

    json_text = json.dumps(manifest)
    assert parse_manifest_text(json_text) == manifest

    with pytest.raises(PolicyManifestError):
        parse_manifest_text('')


# ---------------------------------------------------------------------------
# Django API tests
# ---------------------------------------------------------------------------


@override_settings(AUTH_MODE='local')
class PolicyGitOpsAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        ensure_groups_exist()

        self.viewer = User.objects.create_user(
            username='viewer-gitops',
            email='viewer-gitops@example.com',
            password='password123',
        )
        assign_role(self.viewer, ROLE_VIEWER)
        self.viewer.tenant_id = TENANT_A

        self.operator = User.objects.create_user(
            username='operator-gitops',
            email='operator-gitops@example.com',
            password='password123',
        )
        assign_role(self.operator, ROLE_OPERATOR)
        self.operator.tenant_id = TENANT_A

        self.viewer_client = APIClient()
        self.viewer_client.force_authenticate(user=self.viewer)

        self.operator_client = APIClient()
        self.operator_client.force_authenticate(user=self.operator)

        self.policy_a1 = Policy.objects.create(
            tenant_id=TENANT_A,
            name='Model Allowlist',
            policy_type=Policy.PolicyType.MODEL_RESTRICTION,
            enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
            priority=10,
            enabled=True,
            config={'allowed_models': ['claude-3-7-sonnet']},
            description='Allow Claude',
        )
        self.policy_a2 = Policy.objects.create(
            tenant_id=TENANT_A,
            name='Legacy Tool Rule',
            policy_type=Policy.PolicyType.TOOL_PERMISSION,
            enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
            priority=5,
            enabled=True,
            config={'denied_tools': ['shell']},
            description='Deny shell',
        )
        self.policy_b = Policy.objects.create(
            tenant_id=TENANT_B,
            name='Tenant B Secret Policy',
            policy_type=Policy.PolicyType.MODEL_RESTRICTION,
            enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
            priority=50,
            enabled=True,
            config={'blocked_models': ['gpt-4o']},
            description='Other tenant',
        )

    def test_export_manifest_json_and_yaml_with_tenant_isolation(self):
        url = reverse('zentinelle:policy-manifest')

        json_resp = self.viewer_client.get(url, {'format': 'json'})
        assert json_resp.status_code == 200
        body = json_resp.json()
        assert body['version'] == '1'
        assert body['tenant_id'] == TENANT_A
        assert [p['name'] for p in body['policies']] == ['Legacy Tool Rule', 'Model Allowlist']

        yaml_resp = self.viewer_client.get(url, {'format': 'yaml'})
        assert yaml_resp.status_code == 200
        assert 'yaml' in yaml_resp['Content-Type']
        parsed = parse_manifest_text(yaml_resp.content.decode('utf-8'))
        assert parsed == body

        bad_resp = self.viewer_client.get(url, {'format': 'xml'})
        assert bad_resp.status_code == 400

    def test_diff_endpoint_viewer_readable(self):
        url = reverse('zentinelle:policy-manifest-diff')
        candidate = {
            'version': '1',
            'policies': [
                {
                    'name': 'Model Allowlist',
                    'policy_type': 'model_restriction',
                    'enforcement': 'audit',
                    'priority': 10,
                    'config': {'allowed_models': ['claude-3-7-sonnet', 'gpt-4o']},
                    'description': 'Allow Claude',
                },
                {
                    'name': 'New Guardrail',
                    'policy_type': 'tool_permission',
                    'config': {'denied_tools': ['delete_file']},
                },
            ],
        }
        resp = self.viewer_client.post(url, {'manifest': candidate}, format='json')
        assert resp.status_code == 200
        diff = resp.json()['diff']
        assert [c['name'] for c in diff['create']] == ['New Guardrail']
        assert [u['name'] for u in diff['update']] == ['Model Allowlist']
        assert diff['orphan'] == ['Legacy Tool Rule']

    def test_apply_viewer_forbidden_and_operator_dry_run_vs_live_apply(self):
        url = reverse('zentinelle:policy-manifest-apply')
        candidate = {
            'version': '1',
            'policies': [
                {
                    'name': 'Model Allowlist',
                    'policy_type': 'model_restriction',
                    'enforcement': 'enforce',
                    'priority': 25,
                    'config': {'allowed_models': ['claude-3-7-sonnet', 'gpt-4o']},
                    'description': 'Updated allowlist',
                },
                {
                    'name': 'Added Tool Policy',
                    'policy_type': 'tool_permission',
                    'config': {'denied_tools': ['rm']},
                },
            ],
        }

        # Viewer cannot apply
        viewer_resp = self.viewer_client.post(
            url, {'manifest': candidate, 'dry_run': True}, format='json'
        )
        assert viewer_resp.status_code == 403

        # Operator dry-run (default) does not mutate DB
        dry_resp = self.operator_client.post(
            url, {'manifest': candidate, 'prune': True}, format='json'
        )
        assert dry_resp.status_code == 200
        dry_body = dry_resp.json()
        assert dry_body['dry_run'] is True
        assert dry_body['applied'] is False
        assert dry_body['summary']['created'] == 1
        assert dry_body['summary']['updated'] == 1
        assert dry_body['summary']['pruned'] == 1
        assert Policy.objects.filter(tenant_id=TENANT_A).count() == 2

        # Operator live apply with prune=True creates, updates, and soft-disables orphan
        live_resp = self.operator_client.post(
            url, {'manifest': candidate, 'dry_run': False, 'prune': True}, format='json'
        )
        assert live_resp.status_code == 200
        live_body = live_resp.json()
        assert live_body['dry_run'] is False
        assert live_body['applied'] is True
        assert live_body['summary']['created'] == 1
        assert live_body['summary']['updated'] == 1
        assert live_body['summary']['pruned'] == 1

        self.policy_a1.refresh_from_db()
        assert self.policy_a1.priority == 25
        assert self.policy_a1.config == {'allowed_models': ['claude-3-7-sonnet', 'gpt-4o']}
        assert Policy.objects.filter(tenant_id=TENANT_A, name='Added Tool Policy').exists()

        # Orphan is soft-disabled, not deleted
        self.policy_a2.refresh_from_db()
        assert self.policy_a2.enabled is False

        # Tenant B is untouched
        self.policy_b.refresh_from_db()
        assert self.policy_b.enabled is True
        assert Policy.objects.filter(tenant_id=TENANT_B).count() == 1

    def test_shadow_simulation_compares_before_and_after_without_db_mutation(self):
        url = reverse('zentinelle:policy-manifest-simulate')
        candidate = {
            'version': '1',
            'policies': [
                {
                    'name': 'Model Allowlist',
                    'policy_type': 'model_restriction',
                    'enforcement': 'enforce',
                    'priority': 10,
                    'config': {'allowed_models': ['claude-3-7-sonnet', 'gpt-4o']},
                },
                {
                    'name': 'Legacy Tool Rule',
                    'policy_type': 'tool_permission',
                    'enforcement': 'enforce',
                    'priority': 5,
                    'config': {'denied_tools': ['shell', 'delete_file']},
                },
            ],
        }
        scenarios = [
            {
                'action': 'llm:request',
                'agent_type': 'coding',
                'context': {'model': 'gpt-4o', 'provider': 'openai'},
            },
            {
                'action': 'tool_call',
                'agent_type': 'coding',
                'context': {'tool_name': 'delete_file'},
            },
            {
                'action': 'llm:request',
                'agent_type': 'coding',
                'context': {'model': 'claude-3-7-sonnet', 'provider': 'anthropic'},
            },
        ]

        resp = self.viewer_client.post(
            url,
            {'manifest': candidate, 'scenarios': scenarios},
            format='json',
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body['total_scenarios'] == 3
        assert body['changed_count'] == 2

        # Scenario 0: gpt-4o was denied before, allowed after
        assert body['results'][0]['before']['allowed'] is False
        assert body['results'][0]['after']['allowed'] is True
        assert body['results'][0]['changed'] is True

        # Scenario 1: delete_file was allowed before, denied after
        assert body['results'][1]['before']['allowed'] is True
        assert body['results'][1]['after']['allowed'] is False
        assert body['results'][1]['changed'] is True

        # Scenario 2: claude-3-7-sonnet allowed both before and after
        assert body['results'][2]['before']['allowed'] is True
        assert body['results'][2]['after']['allowed'] is True
        assert body['results'][2]['changed'] is False

        # DB was not mutated
        self.policy_a1.refresh_from_db()
        assert self.policy_a1.config == {'allowed_models': ['claude-3-7-sonnet']}
