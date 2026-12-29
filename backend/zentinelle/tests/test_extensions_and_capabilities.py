"""Unit and Django API tests for MIT Core vs. Enterprise extension seam (Spec 45 D5)."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from zentinelle.auth.roles import ROLE_VIEWER, assign_role
from zentinelle.extensions import (ENTERPRISE_CAPABILITY_KEYS,
                                   MIT_CORE_CAPABILITIES, ExtensionDescriptor,
                                   discover_extensions, get_edition_info,
                                   has_capability)


class _FakeEntryPoint:
    def __init__(self, name, loader):
        self.name = name
        self._loader = loader

    def load(self):
        return self._loader()


class ExtensionDiscoveryUnitTests(SimpleTestCase):
    """Pure unit tests for zentinelle.extensions (no DB required)."""

    def test_empty_mit_core_default(self):
        extensions = discover_extensions(entry_point_loader=lambda: [])
        self.assertEqual(extensions, [])

        info = get_edition_info(extensions=extensions)
        self.assertEqual(info['edition'], 'core')
        self.assertEqual(info['extensions'], [])
        self.assertEqual(info['capabilities'], sorted(MIT_CORE_CAPABILITIES))
        for enterprise_key in ENTERPRISE_CAPABILITY_KEYS:
            self.assertNotIn(enterprise_key, info['capabilities'])
            self.assertFalse(has_capability(enterprise_key, extensions=extensions))
        for core_key in MIT_CORE_CAPABILITIES:
            self.assertTrue(has_capability(core_key, extensions=extensions))

    def test_mock_enterprise_plugin_merges_capabilities(self):
        descriptor = ExtensionDescriptor(
            name='zentinelle-enterprise',
            version='1.2.3',
            edition='enterprise',
            capabilities=('enterprise.saml_scim', 'enterprise.workload_attestation'),
            hooks={'saml': object()},
        )
        ep = _FakeEntryPoint('enterprise', lambda: (lambda: descriptor))

        extensions = discover_extensions(entry_point_loader=lambda: [ep])
        self.assertEqual(len(extensions), 1)
        self.assertEqual(extensions[0].name, 'zentinelle-enterprise')
        self.assertEqual(extensions[0].edition, 'enterprise')

        info = get_edition_info(extensions=extensions)
        self.assertEqual(info['edition'], 'enterprise')
        self.assertIn('enterprise.saml_scim', info['capabilities'])
        self.assertIn('enterprise.workload_attestation', info['capabilities'])
        self.assertTrue(MIT_CORE_CAPABILITIES.issubset(set(info['capabilities'])))
        self.assertEqual(
            info['extensions'],
            [{
                'name': 'zentinelle-enterprise',
                'version': '1.2.3',
                'edition': 'enterprise',
                'capabilities': ['enterprise.saml_scim', 'enterprise.workload_attestation'],
            }],
        )
        self.assertTrue(has_capability('enterprise.saml_scim', extensions=extensions))
        self.assertFalse(has_capability('enterprise.red_teaming_suite', extensions=extensions))

    def test_dict_descriptor_supported(self):
        ep = _FakeEntryPoint(
            'custom-addon',
            lambda: {
                'name': 'custom-addon',
                'version': '0.1.0',
                'edition': 'core',
                'capabilities': ['core.custom_pack'],
            },
        )
        extensions = discover_extensions(entry_point_loader=lambda: [ep])
        self.assertEqual(len(extensions), 1)
        info = get_edition_info(extensions=extensions)
        self.assertEqual(info['edition'], 'core')
        self.assertIn('core.custom_pack', info['capabilities'])

    def test_broken_plugin_is_isolated_without_crashing_core(self):
        def _boom_import():
            raise ImportError('missing optional enterprise dep')

        def _boom_call():
            def _register():
                raise RuntimeError('plugin init exploded')
            return _register

        healthy = ExtensionDescriptor(
            name='healthy-enterprise',
            version='2.0.0',
            edition='enterprise',
            capabilities=('enterprise.mfa_enforcement',),
        )
        eps = [
            _FakeEntryPoint('broken-import', _boom_import),
            _FakeEntryPoint('broken-call', _boom_call),
            _FakeEntryPoint('bad-type', lambda: 12345),
            _FakeEntryPoint('healthy', lambda: healthy),
        ]

        extensions = discover_extensions(entry_point_loader=lambda: eps)
        self.assertEqual(len(extensions), 1)
        self.assertEqual(extensions[0].name, 'healthy-enterprise')
        self.assertTrue(has_capability('enterprise.mfa_enforcement', extensions=extensions))

    def test_broken_entry_point_enumerator_falls_back_to_core(self):
        def _broken_loader():
            raise OSError('metadata unreadable')

        extensions = discover_extensions(entry_point_loader=_broken_loader)
        self.assertEqual(extensions, [])
        self.assertEqual(get_edition_info(extensions=extensions)['edition'], 'core')


class CapabilitiesAPITests(TestCase):
    """Django API tests for GET /api/zentinelle/v1/capabilities."""

    def setUp(self):
        self.client = APIClient()
        self.viewer = get_user_model().objects.create_user(
            username='capabilities-viewer',
            password='viewer-password-123',
        )
        assign_role(self.viewer, ROLE_VIEWER)

    @override_settings(ZENTINELLE_AUTH_MODE='portal')
    def test_unauthenticated_rejected(self):
        response = self.client.get('/api/zentinelle/v1/capabilities')
        self.assertIn(response.status_code, (401, 403))

    @override_settings(ZENTINELLE_AUTH_MODE='portal')
    @patch('zentinelle.extensions.discover_extensions', return_value=[])
    def test_viewer_gets_mit_core_capabilities(self, _mock_discover):
        self.client.force_authenticate(self.viewer)
        response = self.client.get('/api/zentinelle/v1/capabilities')
        self.assertEqual(response.status_code, 200)

        payload = response.json()
        self.assertEqual(payload['edition'], 'core')
        self.assertEqual(payload['extensions'], [])
        self.assertEqual(payload['capabilities'], sorted(MIT_CORE_CAPABILITIES))
        self.assertIn('core.policy_engine', payload['capabilities'])
        self.assertIn('core.cyclonedx_ai_bom', payload['capabilities'])
        self.assertIn('core.worm_checkpoints', payload['capabilities'])

    @override_settings(ZENTINELLE_AUTH_MODE='portal')
    def test_enterprise_extension_reflected_in_api(self):
        enterprise_ext = ExtensionDescriptor(
            name='zentinelle-enterprise',
            version='1.0.0',
            edition='enterprise',
            capabilities=('enterprise.saml_scim', 'enterprise.red_teaming_suite'),
        )
        self.client.force_authenticate(self.viewer)
        with patch('zentinelle.extensions.discover_extensions', return_value=[enterprise_ext]):
            response = self.client.get('/api/zentinelle/v1/capabilities')

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['edition'], 'enterprise')
        self.assertIn('enterprise.saml_scim', payload['capabilities'])
        self.assertIn('enterprise.red_teaming_suite', payload['capabilities'])
        self.assertIn('core.policy_engine', payload['capabilities'])
        self.assertEqual(len(payload['extensions']), 1)
        self.assertEqual(payload['extensions'][0]['name'], 'zentinelle-enterprise')
