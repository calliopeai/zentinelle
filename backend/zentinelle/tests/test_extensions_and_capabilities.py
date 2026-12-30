"""Unit and Django API tests for MIT Core vs. Enterprise extension seam (Spec 45 D5)."""
import hashlib
import hmac
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.resolver import StandaloneTenantResolver
from zentinelle.auth.roles import ROLE_VIEWER, assign_role
from zentinelle.extensions import (ENTERPRISE_CAPABILITY_KEYS,
                                   MIT_CORE_CAPABILITIES, ExtensionDescriptor,
                                   discover_extensions, filter_capabilities,
                                   get_edition_info, has_capability,
                                   is_enterprise_capability)
from zentinelle.models import License, ZentinelleLicense
from zentinelle.services.license_service import LicenseService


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

    def test_core_edition_plugin_cannot_grant_enterprise_or_wildcard_capabilities(self):
        smuggler = ExtensionDescriptor(
            name='untrusted-core-addon',
            version='1.0.0',
            edition='core',
            capabilities=('core.custom_pack', 'enterprise.saml_scim', '*'),
        )
        info = get_edition_info(extensions=[smuggler])
        self.assertEqual(info['edition'], 'core')
        self.assertIn('core.custom_pack', info['capabilities'])
        self.assertNotIn('enterprise.saml_scim', info['capabilities'])
        self.assertNotIn('*', info['capabilities'])
        self.assertFalse(has_capability('enterprise.saml_scim', extensions=[smuggler]))
        self.assertFalse(has_capability('*', extensions=[smuggler]))

    def test_filter_capabilities_enforces_extensions_single_source_of_truth(self):
        raw = [
            'policy_engine',
            'core.policy_engine',
            'enterprise.saml_scim',
            'enterprise.red_teaming_suite',
            '*',
        ]
        self.assertTrue(is_enterprise_capability('enterprise.saml_scim'))
        self.assertTrue(is_enterprise_capability('*'))
        self.assertFalse(is_enterprise_capability('core.policy_engine'))

        # Without any enterprise extension, all enterprise.* and * are stripped
        core_only = filter_capabilities(raw, extensions=[])
        self.assertEqual(core_only, ['policy_engine', 'core.policy_engine'])

        # With an enterprise extension providing only saml_scim, only saml_scim survives
        enterprise_ext = ExtensionDescriptor(
            name='zentinelle-enterprise',
            version='1.0.0',
            edition='enterprise',
            capabilities=('enterprise.saml_scim',),
        )
        with_enterprise = filter_capabilities(raw, extensions=[enterprise_ext])
        self.assertEqual(
            with_enterprise,
            ['policy_engine', 'core.policy_engine', 'enterprise.saml_scim'],
        )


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


class ProductionFailClosedLicenseTests(TestCase):
    """Verify production (DEBUG=False) never fails open on legacy licenses or dev fallbacks."""

    @override_settings(DEBUG=False)
    @patch('zentinelle.extensions.discover_extensions', return_value=[])
    def test_license_service_refuses_dev_mode_in_production(self, _mock_discover):
        service = LicenseService()
        with patch.dict(
            'os.environ',
            {'CALLIOPE_DEV_MODE': 'true', 'ALLOW_DEV_LICENSE_FALLBACK': 'true'},
            clear=False,
        ):
            self.assertFalse(service.is_dev_mode)
            result = service.validate()
            self.assertFalse(result.is_valid)
            self.assertEqual(result.mode, 'none')

    @override_settings(DEBUG=True)
    @patch('zentinelle.extensions.discover_extensions', return_value=[])
    def test_license_service_dev_mode_never_grants_wildcard_or_enterprise(self, _mock_discover):
        service = LicenseService()
        with patch.dict('os.environ', {'ALLOW_DEV_LICENSE_FALLBACK': 'true'}, clear=False):
            self.assertTrue(service.is_dev_mode)
            result = service.validate()
            self.assertTrue(result.is_valid)
            self.assertEqual(result.mode, 'dev')
            self.assertNotIn('*', result.features)
            for enterprise_key in ENTERPRISE_CAPABILITY_KEYS:
                self.assertNotIn(enterprise_key, result.features)
            self.assertEqual(result.features, sorted(MIT_CORE_CAPABILITIES))

    @override_settings(DEBUG=False)
    def test_license_service_refuses_offline_hmac_token_in_production(self):
        service = LicenseService()
        result = service.validate(offline_token='forged.hmac.token')
        self.assertFalse(result.is_valid)
        self.assertEqual(result.mode, 'offline')

    @override_settings(DEBUG=False)
    @patch('zentinelle.extensions.discover_extensions', return_value=[])
    def test_license_service_online_strips_enterprise_features_without_plugin(self, _mock_discover):
        lic = License.objects.create(
            tenant_id='tenant-online-1',
            license_type=License.LicenseType.MANAGED,
            status=License.Status.ACTIVE,
            features={
                'ai_gateway': True,
                'enterprise.saml_scim': True,
                '*': True,
                'disabled_feature': False,
            },
        )
        result = LicenseService().validate_online(lic.license_key)
        self.assertTrue(result.is_valid)
        self.assertIn('ai_gateway', result.features)
        self.assertNotIn('enterprise.saml_scim', result.features)
        self.assertNotIn('*', result.features)
        self.assertNotIn('disabled_feature', result.features)

    @override_settings(DEBUG=False)
    @patch('zentinelle.extensions.discover_extensions', return_value=[])
    def test_zentinelle_license_cannot_grant_enterprise_capabilities_without_plugin(self, _mock_discover):
        ZentinelleLicense.objects.create(
            tenant_id='tenant-legacy-1',
            agent_entitlement_count=50,
            features={
                'policy_engine': True,
                'enterprise.saml_scim': True,
                'enterprise.red_teaming_suite': True,
                '*': True,
                'disabled_flag': False,
            },
        )
        ctx = StandaloneTenantResolver().get_tenant('tenant-legacy-1')
        self.assertEqual(ctx.status, 'active')
        self.assertIn('policy_engine', ctx.features)
        self.assertNotIn('enterprise.saml_scim', ctx.features)
        self.assertNotIn('enterprise.red_teaming_suite', ctx.features)
        self.assertNotIn('*', ctx.features)
        self.assertNotIn('disabled_flag', ctx.features)

    @override_settings(DEBUG=False)
    def test_zentinelle_license_grants_enterprise_capability_only_when_plugin_registered(self):
        ZentinelleLicense.objects.create(
            tenant_id='tenant-legacy-ent',
            agent_entitlement_count=50,
            features={
                'policy_engine': True,
                'enterprise.saml_scim': True,
                'enterprise.red_teaming_suite': True,
                '*': True,
            },
        )
        enterprise_ext = ExtensionDescriptor(
            name='zentinelle-enterprise',
            version='1.0.0',
            edition='enterprise',
            capabilities=('enterprise.saml_scim',),
        )
        with patch('zentinelle.extensions.discover_extensions', return_value=[enterprise_ext]):
            ctx = StandaloneTenantResolver().get_tenant('tenant-legacy-ent')

        self.assertEqual(ctx.status, 'active')
        self.assertEqual(ctx.features, ['policy_engine', 'enterprise.saml_scim'])

    @override_settings(DEBUG=False)
    def test_expired_zentinelle_license_grants_no_features(self):
        ZentinelleLicense.objects.create(
            tenant_id='tenant-expired',
            agent_entitlement_count=10,
            features={'policy_engine': True, 'enterprise.saml_scim': True},
            valid_until=timezone.now() - timedelta(days=1),
        )
        ctx = StandaloneTenantResolver().get_tenant('tenant-expired')
        self.assertEqual(ctx.status, 'expired')
        self.assertEqual(ctx.features, [])

    @override_settings(DEBUG=False)
    def test_resolver_refuses_dev_token_fallback_in_production(self):
        resolver = StandaloneTenantResolver()
        with patch.dict(
            'os.environ',
            {'DEBUG': 'True', 'ALLOW_DEV_LICENSE_FALLBACK': 'true'},
            clear=False,
        ):
            auth = resolver.validate_token('any-dev-token')
            self.assertFalse(auth.valid)

    @override_settings(DEBUG=True)
    def test_resolver_dev_token_fallback_requires_explicit_opt_in(self):
        resolver = StandaloneTenantResolver()
        with patch.dict('os.environ', {'ALLOW_DEV_LICENSE_FALLBACK': ''}, clear=False):
            self.assertFalse(resolver.validate_token('any-dev-token').valid)
        with patch.dict('os.environ', {'ALLOW_DEV_LICENSE_FALLBACK': 'true'}, clear=False):
            auth = resolver.validate_token('any-dev-token')
            self.assertTrue(auth.valid)
            self.assertEqual(auth.user_id, 'dev-user')

    @override_settings(DEBUG=False)
    def test_bootstrap_hmac_refuses_dev_placeholder_secrets_in_production(self):
        from zentinelle.api.views.register import BootstrapTokenPermission

        tenant_id = 'tenant-hmac-test'
        for placeholder in ('dev-bootstrap-secret', 'dev-insecure-fallback', 'change-me-in-production'):
            sig = hmac.new(placeholder.encode(), tenant_id.encode(), hashlib.sha256).hexdigest()
            token = f'bt_{tenant_id}_{sig}'
            request = type('Request', (), {'META': {'HTTP_X_ZENTINELLE_BOOTSTRAP': token}})()
            with self.subTest(placeholder=placeholder), patch.dict(
                'os.environ', {'ZENTINELLE_BOOTSTRAP_SECRET': placeholder}, clear=False
            ):
                self.assertFalse(BootstrapTokenPermission().has_permission(request, None))
