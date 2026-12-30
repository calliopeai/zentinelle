"""
Comprehensive tests for Enterprise Identity & Workload Attestation (#585):
1. Multi-tenant portal membership, tenant switching, and cross-tenant isolation
2. Granular 7-role least-privilege RBAC + exportAuditLogs restriction
3. OIDC ES256/PS256 + per-tenant IdP, SAML 2.0, SCIM 2.0 with session revocation, TOTP MFA
4. APIKey rate_limit (429), allowed_ips (403), rotation grace window, single-use
   EnrollmentToken, and K8s SA / SPIFFE JWT-SVID / AWS STS workload attestation
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import time
import xml.etree.ElementTree as ET
from unittest.mock import patch

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.mfa import totp_at
from zentinelle.auth.oidc import OIDCCallbackView, _get_config
from zentinelle.auth.roles import (ROLE_ADMIN, ROLE_APPROVER, ROLE_AUDITOR,
                                   ROLE_FINOPS_ANALYST,
                                   ROLE_INCIDENT_RESPONDER, ROLE_OPERATOR,
                                   ROLE_SECURITY_POLICY_AUTHOR, ROLE_VIEWER,
                                   assign_role, can_admin, can_approve,
                                   can_export_audit, can_manage_incidents,
                                   can_manage_policies, can_mutate, can_view,
                                   can_view_finops, has_permission)
from zentinelle.models import (AgentEndpoint, APIKey, EnrollmentToken, Policy,
                               SCIMToken, TenantConfig, TenantIdentityProvider,
                               TenantMembership, UserMFADevice)
from zentinelle.schema.auth_helpers import (get_request_tenant_id,
                                            user_has_org_access)

User = get_user_model()


def _create_endpoint(tenant_id, agent_id):
    key, key_hash, prefix = AgentEndpoint.generate_api_key()
    return AgentEndpoint.objects.create(
        tenant_id=tenant_id,
        agent_id=agent_id,
        name=agent_id,
        agent_type=AgentEndpoint.AgentType.CUSTOM,
        api_key_hash=key_hash,
        api_key_prefix=prefix,
    ), key


def _generate_self_signed_rsa():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'idp.example.com')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(private_key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode('ascii')
    der_b64 = base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode('ascii')
    return private_key, pem, der_b64


def _build_signed_saml_response(
    private_key,
    cert_der_b64,
    issuer='https://idp.example.com/entity',
    audience='http://testserver/api/zentinelle/v1/identity/saml/tenant-saml/metadata',
    name_id='alice@tenant-saml.example.com',
    role='security_policy_author',
    in_response_to='_req_123',
    not_on_or_after=None,
):
    now = datetime.datetime.now(datetime.timezone.utc)
    nb = (now - datetime.timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    noa = not_on_or_after or (now + datetime.timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')

    signed_info_xml = (
        '<ds:SignedInfo xmlns:ds="http://www.w3.org/2000/09/xmldsig#">'
        '<ds:CanonicalizationMethod Algorithm="http://www.w3.org/2001/10/xml-exc-c14n#"/>'
        '<ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"/>'
        '<ds:Reference URI="#_assertion_1">'
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        '<ds:DigestValue>dummy</ds:DigestValue>'
        '</ds:Reference>'
        '</ds:SignedInfo>'
    )
    signed_info_el = ET.fromstring(signed_info_xml)
    c14n = ET.canonicalize(ET.tostring(signed_info_el, encoding='unicode')).encode('utf-8')
    sig_bytes = private_key.sign(c14n, padding.PKCS1v15(), hashes.SHA256())
    sig_b64 = base64.b64encode(sig_bytes).decode('ascii')

    xml = (
        f'<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" '
        f'xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
        f'xmlns:ds="http://www.w3.org/2000/09/xmldsig#" '
        f'ID="_resp_1" Version="2.0" InResponseTo="{in_response_to}">'
        f'<saml:Issuer>{issuer}</saml:Issuer>'
        '<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>'
        '<saml:Assertion ID="_assertion_1" Version="2.0">'
        f'<saml:Issuer>{issuer}</saml:Issuer>'
        '<ds:Signature>'
        f'{signed_info_xml}'
        f'<ds:SignatureValue>{sig_b64}</ds:SignatureValue>'
        f'<ds:KeyInfo><ds:X509Data><ds:X509Certificate>{cert_der_b64}</ds:X509Certificate></ds:X509Data></ds:KeyInfo>'
        '</ds:Signature>'
        '<saml:Subject>'
        f'<saml:NameID>{name_id}</saml:NameID>'
        f'<saml:SubjectConfirmationData InResponseTo="{in_response_to}"/>'
        '</saml:Subject>'
        f'<saml:Conditions NotBefore="{nb}" NotOnOrAfter="{noa}">'
        f'<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>'
        '</saml:Conditions>'
        '<saml:AttributeStatement>'
        f'<saml:Attribute Name="email"><saml:AttributeValue>{name_id}</saml:AttributeValue></saml:Attribute>'
        f'<saml:Attribute Name="role"><saml:AttributeValue>{role}</saml:AttributeValue></saml:Attribute>'
        '</saml:AttributeStatement>'
        '</saml:Assertion>'
        '</samlp:Response>'
    )
    return base64.b64encode(xml.encode('utf-8')).decode('ascii')


@override_settings(AUTH_MODE='local')
class MultiTenantPortalMembershipTests(TestCase):
    """Two tenants on the same portal with strict cross-tenant isolation & switching."""

    def setUp(self):
        self.tenant_a = 'tenant-alpha'
        self.tenant_b = 'tenant-beta'
        self.ep_a, _ = _create_endpoint(self.tenant_a, 'alpha-bot')
        self.ep_b, _ = _create_endpoint(self.tenant_b, 'beta-bot')
        Policy.objects.create(
            tenant_id=self.tenant_a,
            name='Alpha Policy',
            policy_type=Policy.PolicyType.RATE_LIMIT,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enforcement=Policy.Enforcement.ENFORCE,
            config={'requests_per_minute': 10},
        )
        Policy.objects.create(
            tenant_id=self.tenant_b,
            name='Beta Policy',
            policy_type=Policy.PolicyType.RATE_LIMIT,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enforcement=Policy.Enforcement.ENFORCE,
            config={'requests_per_minute': 20},
        )

        self.user_a = User.objects.create_user(username='alice', password='pw')
        TenantMembership.objects.create(
            user_id=str(self.user_a.pk),
            tenant_id=self.tenant_a,
            role=ROLE_ADMIN,
            is_active=True,
            is_default=True,
        )

        self.user_both = User.objects.create_user(username='bob', password='pw')
        TenantMembership.objects.create(
            user_id=str(self.user_both.pk),
            tenant_id=self.tenant_a,
            role=ROLE_VIEWER,
            is_active=True,
            is_default=True,
        )
        TenantMembership.objects.create(
            user_id=str(self.user_both.pk),
            tenant_id=self.tenant_b,
            role=ROLE_AUDITOR,
            is_active=True,
            is_default=False,
        )

    def test_cross_tenant_isolation_and_switch_denial(self):
        client = APIClient()
        client.force_login(self.user_a)

        # User A sees tenant_a endpoint, cannot see tenant_b endpoint
        r_a = client.get('/api/zentinelle/v1/effective-policy', {'endpoint': str(self.ep_a.id)})
        self.assertEqual(r_a.status_code, 200)
        self.assertEqual([p['name'] for p in r_a.json()['policies']], ['Alpha Policy'])

        r_b = client.get('/api/zentinelle/v1/effective-policy', {'endpoint': str(self.ep_b.id)})
        self.assertEqual(r_b.status_code, 404)

        # User A cannot switch to tenant_b -> 403
        sw = client.post('/api/zentinelle/v1/identity/tenants/switch', {'tenant_id': self.tenant_b}, format='json')
        self.assertEqual(sw.status_code, 403)

        # Schema helper enforces strict membership isolation even for tenant admins
        self.assertTrue(user_has_org_access(self.user_a, self.tenant_a))
        self.assertFalse(user_has_org_access(self.user_a, self.tenant_b))
        self.assertEqual(get_request_tenant_id(self.user_a), self.tenant_a)

    def test_multi_tenant_user_can_list_and_switch_tenants(self):
        client = APIClient()
        client.force_login(self.user_both)

        listing = client.get('/api/zentinelle/v1/identity/tenants')
        self.assertEqual(listing.status_code, 200)
        body = listing.json()
        self.assertEqual(body['active_tenant_id'], self.tenant_a)
        self.assertEqual({t['tenant_id'] for t in body['tenants']}, {self.tenant_a, self.tenant_b})

        # Switch to tenant_b
        sw = client.post('/api/zentinelle/v1/identity/tenants/switch', {'tenant_id': self.tenant_b}, format='json')
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw.json()['active_tenant_id'], self.tenant_b)
        self.assertEqual(sw.json()['role'], ROLE_AUDITOR)

        # Now effective-policy resolves tenant_b and refuses tenant_a
        r_b = client.get('/api/zentinelle/v1/effective-policy', {'endpoint': str(self.ep_b.id)})
        self.assertEqual(r_b.status_code, 200)
        self.assertEqual([p['name'] for p in r_b.json()['policies']], ['Beta Policy'])

        r_a = client.get('/api/zentinelle/v1/effective-policy', {'endpoint': str(self.ep_a.id)})
        self.assertEqual(r_a.status_code, 404)


@override_settings(AUTH_MODE='local')
class GranularRBACTests(TestCase):
    """All 7 least-privilege roles + backwards-compatible operator alias + exportAuditLogs."""

    def _user_with_role(self, username, role):
        u = User.objects.create_user(username=username, password='pw')
        assign_role(u, role)
        return u

    def test_seven_granular_roles_and_operator_alias(self):
        admin = self._user_with_role('r_admin', ROLE_ADMIN)
        author = self._user_with_role('r_author', ROLE_SECURITY_POLICY_AUTHOR)
        approver = self._user_with_role('r_approver', ROLE_APPROVER)
        responder = self._user_with_role('r_responder', ROLE_INCIDENT_RESPONDER)
        finops = self._user_with_role('r_finops', ROLE_FINOPS_ANALYST)
        auditor = self._user_with_role('r_auditor', ROLE_AUDITOR)
        viewer = self._user_with_role('r_viewer', ROLE_VIEWER)
        operator = self._user_with_role('r_operator', ROLE_OPERATOR)

        # Admin has everything
        self.assertTrue(can_admin(admin))
        self.assertTrue(can_export_audit(admin))
        self.assertTrue(can_approve(admin))
        self.assertTrue(can_manage_policies(admin))
        self.assertTrue(can_manage_incidents(admin))
        self.assertTrue(can_view_finops(admin))

        # Security policy author
        self.assertTrue(can_manage_policies(author))
        self.assertTrue(can_mutate(author))
        self.assertFalse(can_approve(author))
        self.assertFalse(can_export_audit(author))
        self.assertFalse(can_admin(author))

        # Approver
        self.assertTrue(can_approve(approver))
        self.assertFalse(can_manage_policies(approver))
        self.assertFalse(can_export_audit(approver))

        # Incident responder
        self.assertTrue(can_manage_incidents(responder))
        self.assertFalse(can_manage_policies(responder))
        self.assertFalse(can_export_audit(responder))

        # FinOps analyst
        self.assertTrue(can_view_finops(finops))
        self.assertTrue(has_permission(finops, 'manage_budgets'))
        self.assertFalse(can_mutate(finops))
        self.assertFalse(can_export_audit(finops))

        # Auditor
        self.assertTrue(can_export_audit(auditor))
        self.assertTrue(can_view(auditor))
        self.assertFalse(can_mutate(auditor))
        self.assertFalse(can_admin(auditor))

        # Viewer
        self.assertTrue(can_view(viewer))
        self.assertFalse(can_export_audit(viewer))
        self.assertFalse(can_mutate(viewer))
        self.assertFalse(can_admin(viewer))

        # Legacy operator alias keeps backwards-compatible permissions
        self.assertTrue(can_mutate(operator))
        self.assertTrue(can_export_audit(operator))
        self.assertTrue(can_approve(operator))
        self.assertTrue(can_manage_policies(operator))
        self.assertTrue(can_manage_incidents(operator))
        self.assertFalse(can_admin(operator))

    def test_graphql_export_audit_logs_denies_viewer_allows_auditor_and_admin(self):
        query = (
            'mutation { exportAuditLogs(startDate: "2026-01-01", endDate: "2026-01-02", format: "json") '
            '{ errors } }'
        )

        viewer = self._user_with_role('gql_viewer', ROLE_VIEWER)
        c_viewer = APIClient()
        c_viewer.force_login(viewer)
        res_v = c_viewer.post('/gql/zentinelle/', {'query': query}, format='json').json()
        self.assertEqual(res_v['errors'][0]['extensions']['code'], 'FORBIDDEN')

        auditor = self._user_with_role('gql_auditor', ROLE_AUDITOR)
        c_auditor = APIClient()
        c_auditor.force_login(auditor)
        res_a = c_auditor.post('/gql/zentinelle/', {'query': query}, format='json').json()
        self.assertNotIn('FORBIDDEN', str(res_a.get('errors', '')))

        admin = self._user_with_role('gql_admin', ROLE_ADMIN)
        c_admin = APIClient()
        c_admin.force_login(admin)
        res_adm = c_admin.post('/gql/zentinelle/', {'query': query}, format='json').json()
        self.assertNotIn('FORBIDDEN', str(res_adm.get('errors', '')))


class OIDCAlgorithmsAndPerTenantIdPTests(TestCase):
    """OIDC ES256/PS256 validation, rejection of none/HS256, and per-tenant IdP config."""

    def setUp(self):
        self.view = OIDCCallbackView()
        self.now = int(time.time())
        self.base_claims = {
            'iss': 'https://idp.tenant-x.example.com',
            'sub': 'user-123',
            'aud': 'client-xyz',
            'exp': self.now + 300,
            'iat': self.now,
            'nonce': 'nonce-abc',
            'email': 'u@tenant-x.example.com',
            'role': 'auditor',
        }
        self.config = {
            'client_id': 'client-xyz',
            'issuer_override': '',
        }
        self.discovery = {
            'issuer': 'https://idp.tenant-x.example.com',
            'jwks_uri': 'https://idp.tenant-x.example.com/.well-known/jwks.json',
        }

    def test_es256_id_token_validated(self):
        ec_priv = ec.generate_private_key(ec.SECP256R1())
        ec_pub_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
        ec_pub_jwk['kid'] = 'ec-key-1'
        token = jwt.encode(self.base_claims, ec_priv, algorithm='ES256', headers={'kid': 'ec-key-1'})

        with patch('zentinelle.auth.oidc._get_jwks', return_value={'keys': [ec_pub_jwk]}):
            claims = self.view._validate_id_token(token, self.config, self.discovery)
        self.assertEqual(claims['sub'], 'user-123')

    def test_ps256_id_token_validated(self):
        rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rsa_pub_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv.public_key()))
        rsa_pub_jwk['kid'] = 'rsa-ps-1'
        token = jwt.encode(self.base_claims, rsa_priv, algorithm='PS256', headers={'kid': 'rsa-ps-1'})

        with patch('zentinelle.auth.oidc._get_jwks', return_value={'keys': [rsa_pub_jwk]}):
            claims = self.view._validate_id_token(token, self.config, self.discovery)
        self.assertEqual(claims['sub'], 'user-123')

    def test_none_and_hs256_tokens_rejected(self):
        hs_token = jwt.encode(
            self.base_claims,
            'super-secret-hmac-key-at-least-32-bytes-long',
            algorithm='HS256',
            headers={'kid': 'k1'},
        )
        with self.assertRaises(ValueError):
            self.view._validate_id_token(hs_token, self.config, self.discovery)

        header_b64 = base64.urlsafe_b64encode(json.dumps({'alg': 'none', 'typ': 'JWT'}).encode()).rstrip(b'=').decode()
        payload_b64 = base64.urlsafe_b64encode(json.dumps(self.base_claims).encode()).rstrip(b'=').decode()
        none_token = f'{header_b64}.{payload_b64}.'
        with self.assertRaises(ValueError):
            self.view._validate_id_token(none_token, self.config, self.discovery)

    def test_per_tenant_idp_config_and_membership_provisioning(self):
        TenantIdentityProvider.objects.create(
            tenant_id='tenant-oidc-1',
            protocol=TenantIdentityProvider.Protocol.OIDC,
            name='Okta Tenant 1',
            enabled=True,
            issuer='https://idp.tenant-x.example.com',
            client_id='client-xyz',
            client_secret='secret-1',
            discovery_url='https://idp.tenant-x.example.com/.well-known/openid-configuration',
            role_claim='role',
        )
        cfg = _get_config(tenant_id='tenant-oidc-1')
        self.assertEqual(cfg['client_id'], 'client-xyz')
        self.assertEqual(cfg['expected_tenant'], 'tenant-oidc-1')

        user = self.view._provision_user(self.base_claims, cfg)
        membership = TenantMembership.objects.get(user_id=str(user.pk), tenant_id='tenant-oidc-1')
        self.assertTrue(membership.is_active)
        self.assertEqual(membership.role, ROLE_AUDITOR)


@override_settings(AUTH_MODE='local')
class SAML2Tests(TestCase):
    """SAML 2.0 SP Metadata, Login initiation, ACS validation, XXE rejection, and provisioning."""

    def setUp(self):
        self.priv, self.cert_pem, self.cert_der_b64 = _generate_self_signed_rsa()
        self.idp = TenantIdentityProvider.objects.create(
            tenant_id='tenant-saml',
            protocol=TenantIdentityProvider.Protocol.SAML,
            name='Corporate SAML',
            enabled=True,
            entity_id='https://idp.example.com/entity',
            sso_url='https://idp.example.com/sso',
            x509_cert=self.cert_pem,
            role_claim='role',
            role_mapping={'security_policy_author': 'security_policy_author'},
        )
        self.client = APIClient()

    def test_metadata_and_login_initiation(self):
        meta = self.client.get('/api/zentinelle/v1/identity/saml/tenant-saml/metadata')
        self.assertEqual(meta.status_code, 200)
        self.assertIn(b'EntityDescriptor', meta.content)
        self.assertIn(b'/identity/saml/tenant-saml/acs', meta.content)

        login_resp = self.client.get('/api/zentinelle/v1/identity/saml/tenant-saml/login')
        self.assertEqual(login_resp.status_code, 302)
        self.assertTrue(login_resp['Location'].startswith('https://idp.example.com/sso?SAMLRequest='))
        self.assertIn('saml_request_id', self.client.session)

    def test_acs_valid_signed_assertion_provisions_membership(self):
        # Prime session with expected InResponseTo
        session = self.client.session
        session['saml_request_id'] = '_req_123'
        session.save()

        saml_b64 = _build_signed_saml_response(self.priv, self.cert_der_b64, in_response_to='_req_123')
        resp = self.client.post(
            '/api/zentinelle/v1/identity/saml/tenant-saml/acs',
            {'SAMLResponse': saml_b64},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertTrue(data['authenticated'])
        self.assertEqual(data['tenant_id'], 'tenant-saml')
        self.assertEqual(data['role'], ROLE_SECURITY_POLICY_AUTHOR)

        user = User.objects.get(username=data['username'])
        membership = TenantMembership.objects.get(user_id=str(user.pk), tenant_id='tenant-saml')
        self.assertEqual(membership.role, ROLE_SECURITY_POLICY_AUTHOR)
        self.assertTrue(membership.is_active)

    def test_acs_rejects_xxe_and_expired_assertion(self):
        xxe_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root>&xxe;</root>'
        resp_xxe = self.client.post(
            '/api/zentinelle/v1/identity/saml/tenant-saml/acs',
            {'SAMLResponse': base64.b64encode(xxe_xml).decode('ascii')},
        )
        self.assertEqual(resp_xxe.status_code, 400)

        expired = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        saml_b64 = _build_signed_saml_response(self.priv, self.cert_der_b64, not_on_or_after=expired)
        resp_exp = self.client.post(
            '/api/zentinelle/v1/identity/saml/tenant-saml/acs',
            {'SAMLResponse': saml_b64},
        )
        self.assertEqual(resp_exp.status_code, 400)


@override_settings(AUTH_MODE='local')
class SCIM2ProvisioningTests(TestCase):
    """SCIM 2.0 user create/list/update/deprovision with immediate Django session revocation."""

    def setUp(self):
        self.token_a, _ = SCIMToken.generate('tenant-scim-a', name='Tenant A SCIM')
        self.token_b, _ = SCIMToken.generate('tenant-scim-b', name='Tenant B SCIM')

    def _scim_client(self, token):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        return c

    def test_scim_create_list_isolate_and_deprovision_revokes_sessions(self):
        scim_a = self._scim_client(self.token_a)
        scim_b = self._scim_client(self.token_b)

        # Create user in tenant A
        created = scim_a.post(
            '/api/zentinelle/v1/scim/v2/Users',
            {
                'userName': 'scim.alice@example.com',
                'name': {'givenName': 'Alice', 'familyName': 'Smith'},
                'emails': [{'value': 'scim.alice@example.com', 'primary': True}],
                'roles': [{'value': 'auditor'}],
                'active': True,
            },
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.content)
        uid = created.json()['id']

        # Tenant B cannot see Tenant A's user
        list_b = scim_b.get('/api/zentinelle/v1/scim/v2/Users')
        self.assertEqual(list_b.status_code, 200)
        self.assertEqual(list_b.json()['totalResults'], 0)
        self.assertEqual(scim_b.get(f'/api/zentinelle/v1/scim/v2/Users/{uid}').status_code, 404)

        # Log the SCIM user into the portal to create an active Django session
        user = User.objects.get(pk=uid)
        portal_client = APIClient()
        portal_client.force_login(user)
        self.assertEqual(portal_client.get('/api/zentinelle/v1/auth/me').status_code, 200)
        self.assertGreaterEqual(Session.objects.count(), 1)

        # Deprovision via SCIM PATCH active=false -> disables user, membership, and revokes session!
        patch_resp = scim_a.patch(
            f'/api/zentinelle/v1/scim/v2/Users/{uid}',
            {
                'schemas': ['urn:ietf:params:scim:api:messages:2.0:PatchOp'],
                'Operations': [{'op': 'replace', 'path': 'active', 'value': False}],
            },
            format='json',
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertFalse(patch_resp.json()['active'])

        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(TenantMembership.objects.get(user_id=str(user.pk), tenant_id='tenant-scim-a').is_active)
        self.assertEqual(Session.objects.count(), 0)

        # Existing portal session cookie is immediately invalidated
        self.assertIn(portal_client.get('/api/zentinelle/v1/auth/me').status_code, (401, 403))

        # SCIM Groups endpoint returns role groups
        groups_resp = scim_a.get('/api/zentinelle/v1/scim/v2/Groups')
        self.assertEqual(groups_resp.status_code, 200)
        self.assertGreaterEqual(groups_resp.json()['totalResults'], 7)


@override_settings(AUTH_MODE='local')
class TOTPMFATests(TestCase):
    """TOTP MFA enrollment, verification, replay protection, recovery code, and disable."""

    def setUp(self):
        self.user = User.objects.create_user(username='mfa_user', password='pw')
        assign_role(self.user, ROLE_ADMIN)
        self.client = APIClient()
        self.client.force_login(self.user)

    def test_enroll_verify_replay_recovery_and_disable(self):
        enroll = self.client.post('/api/zentinelle/v1/identity/mfa/enroll', {'name': 'Phone'}, format='json')
        self.assertEqual(enroll.status_code, 201)
        data = enroll.json()
        secret = data['secret']
        recovery_codes = data['recovery_codes']
        self.assertTrue(data['provisioning_uri'].startswith('otpauth://totp/'))
        self.assertEqual(len(recovery_codes), 8)

        # Invalid code rejected
        bad = self.client.post('/api/zentinelle/v1/identity/mfa/verify', {'code': '000000'}, format='json')
        self.assertEqual(bad.status_code, 400)

        # Valid TOTP code activates device
        valid_code = totp_at(secret)
        ok = self.client.post('/api/zentinelle/v1/identity/mfa/verify', {'code': valid_code}, format='json')
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()['verified'])
        self.assertTrue(ok.json()['active'])

        # Replay of same code in same step rejected
        replay = self.client.post('/api/zentinelle/v1/identity/mfa/verify', {'code': valid_code}, format='json')
        self.assertEqual(replay.status_code, 400)

        # Recovery code succeeds once and is consumed
        rec1 = self.client.post(
            '/api/zentinelle/v1/identity/mfa/verify',
            {'recovery_code': recovery_codes[0]},
            format='json',
        )
        self.assertEqual(rec1.status_code, 200)
        self.assertEqual(rec1.json()['remaining_recovery_codes'], 7)

        rec_reuse = self.client.post(
            '/api/zentinelle/v1/identity/mfa/verify',
            {'recovery_code': recovery_codes[0]},
            format='json',
        )
        self.assertEqual(rec_reuse.status_code, 400)

        # Disable MFA using another recovery code
        disable = self.client.post(
            '/api/zentinelle/v1/identity/mfa/disable',
            {'recovery_code': recovery_codes[1]},
            format='json',
        )
        self.assertEqual(disable.status_code, 200)
        self.assertFalse(UserMFADevice.objects.filter(user_id=str(self.user.pk)).exists())


@override_settings(AUTH_MODE='local')
class APIKeyHardeningTests(TestCase):
    """APIKey rate_limit (429), allowed_ips CIDR (403), and overlapping rotation grace window."""

    def setUp(self):
        cache.clear()
        self.tenant_id = 'tenant-key-hardening'

    def _mint_platform_key(self, **kwargs):
        raw_key, key_hash, key_prefix = APIKey.generate_api_key(key_type=APIKey.KeyType.USER)
        record = APIKey.objects.create(
            tenant_id=self.tenant_id,
            user_id='u1',
            key_type=APIKey.KeyType.USER,
            name='Hardened Key',
            key_prefix=key_prefix,
            key_hash=key_hash,
            scopes=['read', 'write'],
            **kwargs,
        )
        return raw_key, record

    def test_rate_limit_returns_429(self):
        raw_key, _ = self._mint_platform_key(rate_limit=2)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {raw_key}')

        self.assertEqual(client.get('/api/zentinelle/v1/operator/agents').status_code, 200)
        self.assertEqual(client.get('/api/zentinelle/v1/operator/agents').status_code, 200)
        self.assertEqual(client.get('/api/zentinelle/v1/operator/agents').status_code, 429)

    def test_allowed_ips_cidr_enforces_403(self):
        raw_key, _ = self._mint_platform_key(allowed_ips=['10.20.0.0/16'])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {raw_key}')

        allowed = client.get('/api/zentinelle/v1/operator/agents', REMOTE_ADDR='10.20.5.42')
        self.assertEqual(allowed.status_code, 200)

        denied = client.get('/api/zentinelle/v1/operator/agents', REMOTE_ADDR='192.168.1.99')
        self.assertEqual(denied.status_code, 403)

    def test_overlapping_rotation_grace_window(self):
        old_raw, old_rec = self._mint_platform_key()
        new_raw, new_rec = old_rec.rotate(grace_minutes=60)
        self.assertEqual(new_rec.rotated_from_id, old_rec.id)

        old_client = APIClient()
        old_client.credentials(HTTP_AUTHORIZATION=f'Bearer {old_raw}')
        new_client = APIClient()
        new_client.credentials(HTTP_AUTHORIZATION=f'Bearer {new_raw}')

        # Both work during the grace window
        self.assertEqual(old_client.get('/api/zentinelle/v1/operator/agents').status_code, 200)
        self.assertEqual(new_client.get('/api/zentinelle/v1/operator/agents').status_code, 200)

        # Expire the grace window -> old key fails, new key still succeeds
        APIKey.objects.filter(pk=old_rec.pk).update(
            grace_expires_at=timezone.now() - datetime.timedelta(minutes=1)
        )
        self.assertEqual(old_client.get('/api/zentinelle/v1/operator/agents').status_code, 401)
        self.assertEqual(new_client.get('/api/zentinelle/v1/operator/agents').status_code, 200)


@override_settings(AUTH_MODE='local')
class EnrollmentAndWorkloadAttestationTests(TestCase):
    """Single-use EnrollmentToken & K8s SA / SPIFFE JWT-SVID / AWS STS registration."""

    def setUp(self):
        self.tenant_id = 'tenant-attest'
        self.admin = User.objects.create_user(username='attest_admin', password='pw')
        TenantMembership.objects.create(
            user_id=str(self.admin.pk),
            tenant_id=self.tenant_id,
            role=ROLE_ADMIN,
            is_active=True,
            is_default=True,
        )

    def test_single_use_enrollment_token_mint_use_replay_and_expiry(self):
        portal = APIClient()
        portal.force_login(self.admin)
        mint = portal.post(
            '/api/zentinelle/v1/identity/enrollment-tokens',
            {'ttl_minutes': 10, 'max_uses': 1, 'allowed_agent_types': ['custom']},
            format='json',
        )
        self.assertEqual(mint.status_code, 201, mint.content)
        token = mint.json()['token']

        # First registration succeeds
        agent = APIClient()
        r1 = agent.post(
            '/api/zentinelle/v1/register',
            {'agent_type': 'custom', 'name': 'et-agent-1', 'enrollment_token': token},
            format='json',
        )
        self.assertEqual(r1.status_code, 201, r1.content)
        self.assertIn('api_key', r1.json())

        # Replay of single-use token is rejected
        r2 = agent.post(
            '/api/zentinelle/v1/register',
            {'agent_type': 'custom', 'name': 'et-agent-2', 'enrollment_token': token},
            format='json',
        )
        self.assertEqual(r2.status_code, 403)

        # Expired enrollment token is rejected
        exp_token, exp_rec = EnrollmentToken.generate(self.tenant_id, ttl_minutes=5)
        EnrollmentToken.objects.filter(pk=exp_rec.pk).update(
            expires_at=timezone.now() - datetime.timedelta(seconds=10)
        )
        r3 = agent.post(
            '/api/zentinelle/v1/register',
            {'agent_type': 'custom', 'name': 'et-agent-3', 'enrollment_token': exp_token},
            format='json',
        )
        self.assertEqual(r3.status_code, 403)

    def test_k8s_sa_jwt_attestation_registers_without_static_secret(self):
        ec_priv = ec.generate_private_key(ec.SECP256R1())
        ec_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
        ec_jwk['kid'] = 'k8s-key-1'

        TenantConfig.objects.create(
            tenant_id=self.tenant_id,
            settings={
                'workload_attestation': {
                    'k8s_sa': {
                        'enabled': True,
                        'issuer': 'https://kubernetes.default.svc.cluster.local',
                        'audience': 'zentinelle',
                        'jwks': {'keys': [ec_jwk]},
                        'allowed_namespaces': ['ai-prod'],
                    }
                }
            },
        )

        sa_jwt = jwt.encode(
            {
                'iss': 'https://kubernetes.default.svc.cluster.local',
                'aud': 'zentinelle',
                'exp': int(time.time()) + 300,
                'kubernetes.io': {
                    'namespace': 'ai-prod',
                    'serviceaccount': {'name': 'agent-runner'},
                },
            },
            ec_priv,
            algorithm='ES256',
            headers={'kid': 'k8s-key-1'},
        )

        client = APIClient()
        resp = client.post(
            '/api/zentinelle/v1/register',
            {
                'tenant_id': self.tenant_id,
                'agent_type': 'custom',
                'name': 'k8s-attested-agent',
                'attestation': {'method': 'k8s_sa', 'token': sa_jwt},
            },
            format='json',
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        ep = AgentEndpoint.objects.get(tenant_id=self.tenant_id, agent_id=resp.json()['agent_id'])
        self.assertEqual(ep.metadata['workload_identity'], 'k8s:ai-prod/agent-runner')

        # Disallowed namespace rejected
        bad_jwt = jwt.encode(
            {
                'iss': 'https://kubernetes.default.svc.cluster.local',
                'aud': 'zentinelle',
                'exp': int(time.time()) + 300,
                'kubernetes.io': {
                    'namespace': 'untrusted-ns',
                    'serviceaccount': {'name': 'agent-runner'},
                },
            },
            ec_priv,
            algorithm='ES256',
            headers={'kid': 'k8s-key-1'},
        )
        bad_resp = client.post(
            '/api/zentinelle/v1/register',
            {
                'tenant_id': self.tenant_id,
                'agent_type': 'custom',
                'name': 'k8s-bad-agent',
                'attestation': {'method': 'k8s_sa', 'token': bad_jwt},
            },
            format='json',
        )
        self.assertEqual(bad_resp.status_code, 403)

    def test_spiffe_jwt_svid_attestation_registers_without_static_secret(self):
        rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rsa_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv.public_key()))
        rsa_jwk['kid'] = 'spire-1'

        TenantConfig.objects.create(
            tenant_id=self.tenant_id,
            settings={
                'workload_attestation': {
                    'spiffe_jwt': {
                        'enabled': True,
                        'trust_domain': 'prod.acme.internal',
                        'audience': 'zentinelle',
                        'jwks': {'keys': [rsa_jwk]},
                    }
                }
            },
        )

        svid = jwt.encode(
            {
                'sub': 'spiffe://prod.acme.internal/ns/agents/sa/worker',
                'aud': 'zentinelle',
                'exp': int(time.time()) + 300,
            },
            rsa_priv,
            algorithm='PS256',
            headers={'kid': 'spire-1'},
        )

        client = APIClient()
        resp = client.post(
            '/api/zentinelle/v1/register',
            {
                'tenant_id': self.tenant_id,
                'agent_type': 'custom',
                'name': 'spiffe-agent',
                'attestation': {'method': 'spiffe_jwt', 'token': svid},
            },
            format='json',
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        ep = AgentEndpoint.objects.get(tenant_id=self.tenant_id, agent_id=resp.json()['agent_id'])
        self.assertEqual(ep.metadata['workload_identity'], 'spiffe://prod.acme.internal/ns/agents/sa/worker')

    def test_aws_sts_get_caller_identity_attestation_and_static_bootstrap_toggle(self):
        TenantConfig.objects.create(
            tenant_id=self.tenant_id,
            settings={
                'workload_attestation': {
                    'aws_sts': {
                        'enabled': True,
                        'allowed_accounts': ['123456789012'],
                        'allowed_arn_patterns': ['arn:aws:sts::123456789012:assumed-role/agent-role/*'],
                    }
                }
            },
        )

        sts_payload = {
            'method': 'aws_sts',
            'url': 'https://sts.us-east-1.amazonaws.com/?Action=GetCallerIdentity&Version=2011-06-15&X-Amz-Signature=deadbeef',
            'http_method': 'GET',
            'headers': {},
        }

        fake_identity = {
            'Account': '123456789012',
            'Arn': 'arn:aws:sts::123456789012:assumed-role/agent-role/i-012345',
            'UserId': 'AROAEXAMPLE:i-012345',
        }
        client = APIClient()
        with patch('zentinelle.services.workload_attestation._default_aws_sts_verifier', return_value=fake_identity):
            attest_resp = client.post(
                '/api/zentinelle/v1/identity/attest',
                {'tenant_id': self.tenant_id, 'attestation': sts_payload},
                format='json',
            )
            self.assertEqual(attest_resp.status_code, 200, attest_resp.content)
            self.assertTrue(attest_resp.json()['attested'])

            reg_resp = client.post(
                '/api/zentinelle/v1/register',
                {
                    'tenant_id': self.tenant_id,
                    'agent_type': 'custom',
                    'name': 'aws-sts-agent',
                    'attestation': sts_payload,
                },
                format='json',
            )
            self.assertEqual(reg_resp.status_code, 201, reg_resp.content)

        # Static HMAC bootstrap is refused when ZENTINELLE_ALLOW_STATIC_BOOTSTRAP=False
        sig = hmac.new(b'test-bootstrap-secret-xyz', self.tenant_id.encode(), hashlib.sha256).hexdigest()
        bt = f'bt_{self.tenant_id}_{sig}'
        with override_settings(ZENTINELLE_ALLOW_STATIC_BOOTSTRAP=False):
            with patch.dict(os.environ, {'ZENTINELLE_BOOTSTRAP_SECRET': 'test-bootstrap-secret-xyz'}):
                blocked = client.post(
                    '/api/zentinelle/v1/register',
                    {'agent_type': 'custom', 'name': 'hmac-agent'},
                    format='json',
                    HTTP_X_ZENTINELLE_BOOTSTRAP=bt,
                )
                self.assertEqual(blocked.status_code, 403)
