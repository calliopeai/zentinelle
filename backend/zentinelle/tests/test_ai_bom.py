"""Unit and Django API tests for Live AI Bill of Materials (CycloneDX 1.6)."""
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.models import AgentEndpoint, Policy, UsageMetric
from zentinelle.services.ai_bom import format_cyclonedx_bom


def _props_map(component_or_meta):
    return {p['name']: p['value'] for p in component_or_meta.get('properties', [])}


class FormatCycloneDXBomUnitTests(TestCase):
    """Pure unit tests for format_cyclonedx_bom (no DB required)."""

    def test_required_fields_and_deterministic_serial_number(self):
        bom_a1 = format_cyclonedx_bom('tenant-alpha', [], [], [], window_days=30)
        bom_a2 = format_cyclonedx_bom('tenant-alpha', [], [], [], window_days=30)
        bom_b = format_cyclonedx_bom('tenant-beta', [], [], [], window_days=30)

        self.assertEqual(bom_a1['bomFormat'], 'CycloneDX')
        self.assertEqual(bom_a1['specVersion'], '1.6')
        self.assertEqual(bom_a1['version'], 1)
        expected_sn = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'zentinelle:aibom:tenant-alpha')}"
        self.assertEqual(bom_a1['serialNumber'], expected_sn)
        self.assertEqual(bom_a1['serialNumber'], bom_a2['serialNumber'])
        self.assertNotEqual(bom_a1['serialNumber'], bom_b['serialNumber'])

        meta = bom_a1['metadata']
        self.assertTrue(meta['timestamp'].endswith('Z'))
        tool_names = [t['name'] for t in meta['tools']['components']]
        self.assertIn('Zentinelle AI', tool_names)
        self.assertEqual(meta['component']['bom-ref'], 'tenant:tenant-alpha')
        self.assertEqual(meta['component']['type'], 'application')

    def test_empty_fleet_structure(self):
        bom = format_cyclonedx_bom('tenant-empty', [], [], [], window_days=14)
        self.assertEqual(bom['components'], [])
        self.assertEqual(
            bom['dependencies'],
            [{'ref': 'tenant:tenant-empty', 'dependsOn': []}],
        )
        summary = _props_map(bom['metadata'])
        self.assertEqual(summary['zentinelle:total_agents'], '0')
        self.assertEqual(summary['zentinelle:total_models'], '0')
        self.assertEqual(summary['zentinelle:total_policies'], '0')
        self.assertEqual(summary['zentinelle:window_days'], '14')

    def test_agent_model_policy_components_and_dependencies(self):
        policy_uuid = str(uuid.uuid4())
        agents = [
            {
                'agent_id': 'code-bot-1',
                'name': 'Code Bot',
                'agent_type': 'claude_code',
                'status': 'active',
                'health': 'healthy',
                'capabilities': ['chat', 'code'],
                'metadata': {'version': '2.1.0'},
            }
        ]
        models = [
            {
                'provider': 'anthropic',
                'model': 'claude-3-7-sonnet',
                'tokens_window': 125000,
                'cost_usd_window': 1.2345,
                'request_count_window': 42,
            }
        ]
        policies = [
            {
                'id': policy_uuid,
                'name': 'No PII Exfil',
                'policy_type': 'ai_guardrail',
                'enforcement': 'enforce',
                'scope_type': 'organization',
            }
        ]

        bom = format_cyclonedx_bom('tenant-x', agents, models, policies, window_days=30)
        self.assertEqual(len(bom['components']), 3)

        by_ref = {c['bom-ref']: c for c in bom['components']}
        self.assertIn('agent:code-bot-1', by_ref)
        self.assertIn('model:anthropic:claude-3-7-sonnet', by_ref)
        self.assertIn(f'policy:{policy_uuid}', by_ref)

        agent_comp = by_ref['agent:code-bot-1']
        self.assertEqual(agent_comp['type'], 'application')
        self.assertEqual(agent_comp['version'], '2.1.0')
        agent_props = _props_map(agent_comp)
        self.assertEqual(agent_props['zentinelle:kind'], 'agent_endpoint')
        self.assertEqual(agent_props['zentinelle:agent_type'], 'claude_code')
        self.assertEqual(agent_props['zentinelle:status'], 'active')
        self.assertEqual(agent_props['zentinelle:health'], 'healthy')
        self.assertEqual(agent_props['zentinelle:capabilities'], 'chat,code')

        model_comp = by_ref['model:anthropic:claude-3-7-sonnet']
        self.assertEqual(model_comp['type'], 'machine-learning-model')
        self.assertEqual(model_comp['supplier'], {'name': 'anthropic'})
        model_props = _props_map(model_comp)
        self.assertEqual(model_props['zentinelle:kind'], 'llm_model')
        self.assertEqual(model_props['zentinelle:provider'], 'anthropic')
        self.assertEqual(model_props['zentinelle:tokens_window'], '125000')
        self.assertEqual(model_props['zentinelle:cost_usd_window'], '1.234500')
        self.assertEqual(model_props['zentinelle:request_count_window'], '42')

        pol_comp = by_ref[f'policy:{policy_uuid}']
        self.assertEqual(pol_comp['type'], 'service')
        pol_props = _props_map(pol_comp)
        self.assertEqual(pol_props['zentinelle:kind'], 'governance_policy')
        self.assertEqual(pol_props['zentinelle:policy_type'], 'ai_guardrail')
        self.assertEqual(pol_props['zentinelle:enforcement'], 'enforce')
        self.assertEqual(pol_props['zentinelle:scope_type'], 'organization')

        self.assertEqual(len(bom['dependencies']), 1)
        dep = bom['dependencies'][0]
        self.assertEqual(dep['ref'], 'tenant:tenant-x')
        self.assertEqual(
            set(dep['dependsOn']),
            {'agent:code-bot-1', 'model:anthropic:claude-3-7-sonnet', f'policy:{policy_uuid}'},
        )

        summary = _props_map(bom['metadata'])
        self.assertEqual(summary['zentinelle:total_agents'], '1')
        self.assertEqual(summary['zentinelle:total_models'], '1')
        self.assertEqual(summary['zentinelle:total_policies'], '1')

    def test_agent_oci_sbom_external_reference_and_image_digest(self):
        agents = [
            {
                'agent_id': 'astrolift-agent-1',
                'name': 'Astrolift Agent',
                'agent_type': 'claude_code',
                'status': 'active',
                'health': 'healthy',
                'capabilities': ['code'],
                'metadata': {
                    'version': '3.0.0',
                    'sbom_artifact_ref': 'oci://ghcr.io/calliopeai/agent@sha256:abcdef123456',
                    'sbom_format': 'cyclonedx-json',
                    'image_digest': 'sha256:abcdef123456',
                },
            },
            {
                'agent_id': 'config-sbom-agent',
                'name': 'Config SBOM Agent',
                'agent_type': 'custom',
                'status': 'active',
                'health': 'unknown',
                'capabilities': [],
                'config': {
                    'sbom_artifact_ref': 'oci://registry.example.com/img@sha256:999999',
                    'sbom_format': 'spdx-json',
                },
            },
        ]

        bom = format_cyclonedx_bom('tenant-sbom', agents, [], [], window_days=30)
        by_ref = {c['bom-ref']: c for c in bom['components']}

        ep1 = by_ref['agent:astrolift-agent-1']
        self.assertEqual(
            ep1['externalReferences'],
            [
                {
                    'type': 'bom',
                    'url': 'oci://ghcr.io/calliopeai/agent@sha256:abcdef123456',
                    'comment': 'OCI SBOM (cyclonedx-json)',
                }
            ],
        )
        self.assertEqual(_props_map(ep1)['zentinelle:image_digest'], 'sha256:abcdef123456')

        ep2 = by_ref['agent:config-sbom-agent']
        self.assertEqual(
            ep2['externalReferences'],
            [
                {
                    'type': 'bom',
                    'url': 'oci://registry.example.com/img@sha256:999999',
                    'comment': 'OCI SBOM (spdx-json)',
                }
            ],
        )
        self.assertNotIn('zentinelle:image_digest', _props_map(ep2))


class AIBomAPITests(TestCase):
    """Django API tests for GET /api/zentinelle/v1/compliance/ai-bom."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('bom-viewer')
        self.client = APIClient()

        _, key_hash, key_prefix = AgentEndpoint.generate_api_key()
        self.ep_a = AgentEndpoint.objects.create(
            tenant_id='tenant-a',
            agent_id='agent-a1',
            name='Tenant A Agent',
            agent_type=AgentEndpoint.AgentType.CLAUDE_CODE,
            api_key_hash=key_hash,
            api_key_prefix=key_prefix,
            status=AgentEndpoint.Status.ACTIVE,
            health=AgentEndpoint.Health.HEALTHY,
            capabilities=['code'],
            metadata={'version': '1.2.3'},
        )
        _, key_hash_b, key_prefix_b = AgentEndpoint.generate_api_key()
        self.ep_b = AgentEndpoint.objects.create(
            tenant_id='tenant-b',
            agent_id='agent-b1',
            name='Tenant B Agent',
            agent_type=AgentEndpoint.AgentType.CODEX,
            api_key_hash=key_hash_b,
            api_key_prefix=key_prefix_b,
        )

        self.policy_a = Policy.objects.create(
            tenant_id='tenant-a',
            name='Active Guardrail',
            policy_type=Policy.PolicyType.AI_GUARDRAIL,
            enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enabled=True,
        )
        self.policy_a_disabled = Policy.objects.create(
            tenant_id='tenant-a',
            name='Disabled Guardrail',
            policy_type=Policy.PolicyType.AI_GUARDRAIL,
            enforcement=Policy.Enforcement.DISABLED,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enabled=True,
        )
        self.policy_b = Policy.objects.create(
            tenant_id='tenant-b',
            name='Other Tenant Policy',
            policy_type=Policy.PolicyType.AI_GUARDRAIL,
            enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enabled=True,
        )

        now = timezone.now()
        UsageMetric.objects.create(
            tenant_id='tenant-a',
            endpoint=self.ep_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
            value=Decimal('1000'),
            ai_provider='openai',
            ai_model='gpt-4o',
            occurred_at=now - timedelta(days=2),
        )
        UsageMetric.objects.create(
            tenant_id='tenant-a',
            endpoint=self.ep_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_REQUESTS,
            value=Decimal('3'),
            ai_provider='openai',
            ai_model='gpt-4o',
            metadata={'total_estimated_cost': 0.15},
            occurred_at=now - timedelta(days=2),
        )
        # Out-of-window metric for tenant-a
        UsageMetric.objects.create(
            tenant_id='tenant-a',
            endpoint=self.ep_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_REQUESTS,
            value=Decimal('1'),
            ai_provider='openai',
            ai_model='gpt-3.5-old',
            occurred_at=now - timedelta(days=90),
        )
        # Other tenant usage
        UsageMetric.objects.create(
            tenant_id='tenant-b',
            endpoint=self.ep_b,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_REQUESTS,
            value=Decimal('5'),
            ai_provider='anthropic',
            ai_model='claude-3-opus',
            occurred_at=now - timedelta(days=1),
        )

    @override_settings(ZENTINELLE_AUTH_MODE='portal')
    def test_unauthenticated_rejected(self):
        response = self.client.get('/api/zentinelle/v1/compliance/ai-bom')
        self.assertIn(response.status_code, (401, 403))

    @patch('zentinelle.api.views.ai_bom._resolve_tenant_id', return_value='tenant-a')
    def test_tenant_isolation_and_payload(self, _tenant):
        self.client.force_authenticate(self.user)
        response = self.client.get('/api/zentinelle/v1/compliance/ai-bom?window_days=30')
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data['bomFormat'], 'CycloneDX')
        self.assertEqual(data['specVersion'], '1.6')

        refs = {c['bom-ref'] for c in data['components']}
        self.assertIn('agent:agent-a1', refs)
        self.assertIn('model:openai:gpt-4o', refs)
        self.assertIn(f'policy:{self.policy_a.id}', refs)

        # Excluded: other tenant, disabled policy, out-of-window model
        self.assertNotIn('agent:agent-b1', refs)
        self.assertNotIn('model:anthropic:claude-3-opus', refs)
        self.assertNotIn('model:openai:gpt-3.5-old', refs)
        self.assertNotIn(f'policy:{self.policy_a_disabled.id}', refs)
        self.assertNotIn(f'policy:{self.policy_b.id}', refs)

    @patch('zentinelle.api.views.ai_bom._resolve_tenant_id', return_value='tenant-a')
    def test_window_days_clamping_and_validation(self, _tenant):
        self.client.force_authenticate(self.user)

        resp_low = self.client.get('/api/zentinelle/v1/compliance/ai-bom?window_days=0')
        self.assertEqual(resp_low.status_code, 200)
        self.assertEqual(_props_map(resp_low.json()['metadata'])['zentinelle:window_days'], '1')

        resp_high = self.client.get('/api/zentinelle/v1/compliance/ai-bom?window_days=999')
        self.assertEqual(resp_high.status_code, 200)
        self.assertEqual(_props_map(resp_high.json()['metadata'])['zentinelle:window_days'], '365')

        resp_bad = self.client.get('/api/zentinelle/v1/compliance/ai-bom?window_days=abc')
        self.assertEqual(resp_bad.status_code, 400)

    @patch('zentinelle.api.views.ai_bom._resolve_tenant_id', return_value='tenant-a')
    def test_download_attachment_headers(self, _tenant):
        self.client.force_authenticate(self.user)

        for flag in ('1', 'true'):
            response = self.client.get(f'/api/zentinelle/v1/compliance/ai-bom?download={flag}')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'application/vnd.cyclonedx+json')
            self.assertEqual(
                response['Content-Disposition'],
                'attachment; filename="zentinelle-ai-bom-tenant-a.cdx.json"',
            )
            parsed = json.loads(response.content.decode('utf-8'))
            self.assertEqual(parsed['bomFormat'], 'CycloneDX')
            self.assertEqual(parsed['specVersion'], '1.6')
