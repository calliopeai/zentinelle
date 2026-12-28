"""
Tests for the compliance packs service (zentinelle.services.compliance_packs).

All tests use unittest.mock — no database required.
"""
import unittest
from unittest.mock import MagicMock, patch

VALID_POLICY_TYPES = {
    'system_prompt', 'ai_guardrail', 'prompt_injection', 'model_restriction',
    'context_limit', 'output_filter', 'agent_capability', 'agent_memory',
    'agent_delegation', 'human_oversight', 'resource_quota', 'budget_limit',
    'rate_limit', 'behavioral_baseline', 'tool_permission', 'network_policy',
    'secret_access', 'data_access', 'audit_policy', 'session_policy',
    'session_quota', 'data_retention', 'safety_settings', 'multimodal_policy',
}

EXPECTED_PACK_NAMES = {
    'hipaa', 'soc2', 'gdpr', 'eu_ai_act', 'nist_ai_rmf',
    'iso_42001', 'owasp_agentic', 'eu_ai_act_annex_iii',
}


class TestListPacks(unittest.TestCase):
    """test_list_packs_returns_all_packs"""

    def test_list_packs_returns_all_packs(self):
        from zentinelle.services.compliance_packs import list_packs

        packs = list_packs()
        names = {p['name'] for p in packs}
        self.assertEqual(names, EXPECTED_PACK_NAMES)
        self.assertEqual(len(packs), 8)

    def test_list_packs_metadata_shape(self):
        """Each pack metadata entry has the expected keys and no policy list."""
        from zentinelle.services.compliance_packs import list_packs

        for pack in list_packs():
            self.assertIn('name', pack)
            self.assertIn('display_name', pack)
            self.assertIn('version', pack)
            self.assertIn('description', pack)
            self.assertIn('policy_count', pack)
            self.assertNotIn('policies', pack)
            self.assertGreater(pack['policy_count'], 0)


class TestGetPack(unittest.TestCase):
    """test_get_pack_hipaa and test_get_pack_unknown_returns_none"""

    def test_get_pack_hipaa(self):
        from zentinelle.services.compliance_packs import get_pack

        pack = get_pack('hipaa')
        self.assertIsNotNone(pack)
        self.assertEqual(pack['name'], 'hipaa')
        self.assertIn('policies', pack)
        self.assertIsInstance(pack['policies'], list)
        self.assertGreater(len(pack['policies']), 0)

    def test_get_pack_unknown_returns_none(self):
        from zentinelle.services.compliance_packs import get_pack

        result = get_pack('nonexistent_framework_xyz')
        self.assertIsNone(result)

    def test_get_pack_all_known_packs(self):
        from zentinelle.services.compliance_packs import get_pack

        for name in EXPECTED_PACK_NAMES:
            pack = get_pack(name)
            self.assertIsNotNone(pack, f"Pack '{name}' should exist")
            self.assertEqual(pack['name'], name)
            self.assertIsInstance(pack['policies'], list)
            self.assertGreater(len(pack['policies']), 0)


class TestActivatePack(unittest.TestCase):
    """test_activate_pack_creates_policies and test_activate_pack_unknown_raises"""

    @patch('zentinelle.models.Policy')
    def test_activate_pack_creates_policies(self, MockPolicy):
        from zentinelle.services.compliance_packs import (activate_pack,
                                                          get_pack)

        pack = get_pack('hipaa')
        expected_policy_count = len(pack['policies'])

        # Simulate all policies being newly created
        MockPolicy.objects.update_or_create.return_value = (MagicMock(), True)

        result = activate_pack(tenant_id='tenant-abc', pack_name='hipaa')

        self.assertEqual(result['pack'], 'hipaa')
        self.assertIn('version', result)
        self.assertEqual(result['policies_created'], expected_policy_count)
        self.assertEqual(result['policies_updated'], 0)
        self.assertEqual(MockPolicy.objects.update_or_create.call_count, expected_policy_count)

    @patch('zentinelle.models.Policy')
    def test_activate_pack_updates_existing_policies(self, MockPolicy):
        from zentinelle.services.compliance_packs import (activate_pack,
                                                          get_pack)

        pack = get_pack('soc2')
        expected_policy_count = len(pack['policies'])

        # Simulate all policies already existing
        MockPolicy.objects.update_or_create.return_value = (MagicMock(), False)

        result = activate_pack(tenant_id='tenant-abc', pack_name='soc2')

        self.assertEqual(result['policies_created'], 0)
        self.assertEqual(result['policies_updated'], expected_policy_count)

    @patch('zentinelle.models.Policy')
    def test_activate_pack_passes_tenant_id(self, MockPolicy):
        from zentinelle.services.compliance_packs import activate_pack

        MockPolicy.objects.update_or_create.return_value = (MagicMock(), True)
        activate_pack(tenant_id='my-tenant', pack_name='gdpr')

        for c in MockPolicy.objects.update_or_create.call_args_list:
            kwargs = c.kwargs if c.kwargs else c[1]
            self.assertEqual(kwargs.get('tenant_id'), 'my-tenant')

    @patch('zentinelle.models.Policy')
    def test_activate_pack_enforcement_override(self, MockPolicy):
        from zentinelle.services.compliance_packs import activate_pack

        MockPolicy.objects.update_or_create.return_value = (MagicMock(), True)
        activate_pack(tenant_id='t1', pack_name='hipaa', enforcement='audit')

        for c in MockPolicy.objects.update_or_create.call_args_list:
            defaults = c.kwargs.get('defaults', c[1].get('defaults', {}))
            self.assertEqual(defaults.get('enforcement'), 'audit')

    @patch('zentinelle.models.Policy')
    def test_activate_2026_packs_create_policies(self, MockPolicy):
        from zentinelle.services.compliance_packs import (activate_pack,
                                                          get_pack)

        for pack_name in ('iso_42001', 'owasp_agentic', 'eu_ai_act_annex_iii'):
            MockPolicy.objects.update_or_create.reset_mock()
            MockPolicy.objects.update_or_create.return_value = (MagicMock(), True)
            pack = get_pack(pack_name)
            result = activate_pack(tenant_id='tenant-2026', pack_name=pack_name)
            self.assertEqual(result['pack'], pack_name)
            self.assertEqual(result['policies_created'], len(pack['policies']))
            self.assertEqual(result['policies_updated'], 0)
            self.assertEqual(
                MockPolicy.objects.update_or_create.call_count,
                len(pack['policies']),
            )

    def test_activate_pack_unknown_raises(self):
        from zentinelle.services.compliance_packs import activate_pack

        with self.assertRaises(ValueError) as ctx:
            activate_pack(tenant_id='t1', pack_name='iso27001_doesnt_exist')

        self.assertIn('iso27001_doesnt_exist', str(ctx.exception))


class TestAllPacksUseValidPolicyTypes(unittest.TestCase):
    """test_all_packs_use_valid_policy_types"""

    def test_all_packs_use_valid_policy_types(self):
        from zentinelle.models.policy import Policy
        from zentinelle.services.compliance_packs import COMPLIANCE_PACKS

        model_policy_types = set(Policy.PolicyType.values)
        self.assertEqual(VALID_POLICY_TYPES, model_policy_types)

        for pack_name, pack in COMPLIANCE_PACKS.items():
            for policy in pack['policies']:
                policy_type = policy['policy_type']
                self.assertIn(
                    policy_type,
                    model_policy_types,
                    msg=(
                        f"Pack '{pack_name}', policy '{policy['name']}' has "
                        f"invalid policy_type='{policy_type}'. "
                        f"Valid types: {sorted(model_policy_types)}"
                    ),
                )

    def test_all_packs_have_required_policy_fields(self):
        from zentinelle.services.compliance_packs import COMPLIANCE_PACKS

        required_fields = {'name', 'policy_type', 'enforcement', 'priority', 'config'}
        for pack_name, pack in COMPLIANCE_PACKS.items():
            for policy in pack['policies']:
                missing = required_fields - set(policy.keys())
                self.assertFalse(
                    missing,
                    msg=f"Pack '{pack_name}', policy '{policy.get('name')}' missing fields: {missing}",
                )

    def test_all_packs_have_at_least_three_policies(self):
        from zentinelle.services.compliance_packs import COMPLIANCE_PACKS

        for pack_name, pack in COMPLIANCE_PACKS.items():
            self.assertGreaterEqual(
                len(pack['policies']),
                3,
                msg=f"Pack '{pack_name}' should have at least 3 policies",
            )

    def test_pack_enforcement_values_are_valid(self):
        from zentinelle.models.policy import Policy
        from zentinelle.services.compliance_packs import COMPLIANCE_PACKS

        valid_enforcement = set(Policy.Enforcement.values)
        for pack_name, pack in COMPLIANCE_PACKS.items():
            for policy in pack['policies']:
                self.assertIn(
                    policy['enforcement'],
                    valid_enforcement,
                    msg=f"Pack '{pack_name}', policy '{policy['name']}' has invalid enforcement",
                )


if __name__ == '__main__':
    unittest.main()
