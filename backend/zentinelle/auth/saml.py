"""
Pure-Python SAML 2.0 Service Provider helpers for per-tenant enterprise SSO.

Provides:
- SP Metadata XML generation
- AuthnRequest HTTP-Redirect URL generation
- XXE-safe SAMLResponse XML parsing & validation (Audience, NotBefore,
  NotOnOrAfter, InResponseTo, Issuer, X.509 certificate / signature verification)
- Automatic Django user & TenantMembership provisioning
"""
import base64
import hashlib
import logging
import secrets
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from django.contrib.auth import get_user_model

from zentinelle.auth.roles import ROLE_VIEWER, assign_role, normalize_role
from zentinelle.models.identity import TenantIdentityProvider, TenantMembership

logger = logging.getLogger(__name__)
User = get_user_model()

NS_SAMLP = 'urn:oasis:names:tc:SAML:2.0:protocol'
NS_SAML = 'urn:oasis:names:tc:SAML:2.0:assertion'
NS_MD = 'urn:oasis:names:tc:SAML:2.0:metadata'
NS_DS = 'http://www.w3.org/2000/09/xmldsig#'

_CLOCK_SKEW = timedelta(minutes=2)


class SAMLValidationError(ValueError):
    """Raised when a SAML response or assertion fails validation."""


def _safe_parse_xml(xml_bytes: bytes) -> ET.Element:
    """Parse XML while strictly rejecting DTDs / XML entities (XXE protection)."""
    upper = xml_bytes.upper()
    if b'<!DOCTYPE' in upper or b'<!ENTITY' in upper:
        raise SAMLValidationError('XML DTD/entity declarations are forbidden')
    try:
        import defusedxml.ElementTree as DefusedET
        return DefusedET.fromstring(xml_bytes)
    except ImportError:
        return ET.fromstring(xml_bytes)


def _parse_iso_utc(value: str) -> datetime:
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.astimezone(dt_timezone.utc)


def _normalize_cert_pem(cert_text: str) -> bytes:
    cleaned = cert_text.strip()
    if 'BEGIN CERTIFICATE' in cleaned:
        return cleaned.encode('ascii')
    body = ''.join(cleaned.split())
    return (
        f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n"
    ).encode('ascii')


def _normalize_cert_der(cert_text: str) -> bytes:
    cert = x509.load_pem_x509_certificate(_normalize_cert_pem(cert_text))
    from cryptography.hazmat.primitives import serialization
    return cert.public_bytes(serialization.Encoding.DER)


def build_sp_entity_id(tenant_id: str, base_url: str) -> str:
    return f"{base_url.rstrip('/')}/api/zentinelle/v1/identity/saml/{tenant_id}/metadata"


def build_sp_metadata(tenant_id: str, acs_url: str, entity_id: str = None) -> str:
    """Generate SAML 2.0 Service Provider Metadata XML."""
    sp_entity_id = entity_id or acs_url.rsplit('/acs', 1)[0] + '/metadata'
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<md:EntityDescriptor xmlns:md="{NS_MD}" entityID="{escape(sp_entity_id)}">\n'
        '  <md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" '
        'protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">\n'
        '    <md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>\n'
        '    <md:AssertionConsumerService '
        'Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'Location="{escape(acs_url)}" index="1" isDefault="true"/>\n'
        '  </md:SPSSODescriptor>\n'
        '</md:EntityDescriptor>\n'
    )


def build_authn_request(
    idp: TenantIdentityProvider,
    acs_url: str,
    entity_id: str = None,
    relay_state: str = '',
) -> tuple[str, str]:
    """Build an HTTP-Redirect SAML 2.0 AuthnRequest URL and its request ID."""
    if not idp.sso_url:
        raise SAMLValidationError('SAML IdP sso_url is not configured')
    request_id = f"_znt_{secrets.token_hex(16)}"
    issue_instant = datetime.now(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    sp_entity_id = entity_id or acs_url.rsplit('/acs', 1)[0] + '/metadata'

    authn_xml = (
        f'<samlp:AuthnRequest xmlns:samlp="{NS_SAMLP}" xmlns:saml="{NS_SAML}" '
        f'ID="{request_id}" Version="2.0" IssueInstant="{issue_instant}" '
        f'Destination="{escape(idp.sso_url)}" '
        f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'AssertionConsumerServiceURL="{escape(acs_url)}">'
        f'<saml:Issuer>{escape(sp_entity_id)}</saml:Issuer>'
        '</samlp:AuthnRequest>'
    ).encode('utf-8')

    deflated = zlib.compress(authn_xml)[2:-4]
    encoded = base64.b64encode(deflated).decode('ascii')
    params = {'SAMLRequest': encoded}
    if relay_state:
        params['RelayState'] = relay_state
    sep = '&' if '?' in idp.sso_url else '?'
    return f"{idp.sso_url}{sep}{urlencode(params)}", request_id


def _verify_xml_signature(root: ET.Element, idp: TenantIdentityProvider):
    """Verify the X.509 certificate and cryptographic signature when configured."""
    if not idp.x509_cert:
        return

    sig_el = root.find(f'.//{{{NS_DS}}}Signature')
    if sig_el is None:
        raise SAMLValidationError('SAML response is missing required XML Signature')

    cert_el = sig_el.find(f'.//{{{NS_DS}}}X509Certificate')
    if cert_el is None or not (cert_el.text or '').strip():
        raise SAMLValidationError('SAML signature is missing X509Certificate')

    expected_der = _normalize_cert_der(idp.x509_cert)
    presented_der = _normalize_cert_der(cert_el.text)
    if not secrets.compare_digest(expected_der, presented_der):
        raise SAMLValidationError('SAML X.509 certificate does not match configured IdP certificate')

    sig_val_el = sig_el.find(f'{{{NS_DS}}}SignatureValue')
    signed_info_el = sig_el.find(f'{{{NS_DS}}}SignedInfo')
    if sig_val_el is None or signed_info_el is None or not (sig_val_el.text or '').strip():
        raise SAMLValidationError('SAML signature is malformed')

    sig_bytes = base64.b64decode(''.join(sig_val_el.text.split()))
    signed_info_bytes = ET.canonicalize(ET.tostring(signed_info_el, encoding='unicode')).encode('utf-8')

    cert = x509.load_pem_x509_certificate(_normalize_cert_pem(idp.x509_cert))
    pub_key = cert.public_key()
    try:
        if isinstance(pub_key, rsa.RSAPublicKey):
            pub_key.verify(sig_bytes, signed_info_bytes, padding.PKCS1v15(), hashes.SHA256())
        elif isinstance(pub_key, ec.EllipticCurvePublicKey):
            pub_key.verify(sig_bytes, signed_info_bytes, ec.ECDSA(hashes.SHA256()))
        else:
            raise SAMLValidationError('Unsupported X.509 public key algorithm')
    except SAMLValidationError:
        raise
    except Exception as exc:
        raise SAMLValidationError(f'SAML XML signature verification failed: {exc}') from exc


def validate_saml_response(
    saml_response_b64: str,
    idp: TenantIdentityProvider,
    expected_audience: str,
    expected_in_response_to: str = None,
    signature_verifier=None,
) -> dict:
    """Validate a base64-encoded SAML 2.0 Response and extract identity claims."""
    if not saml_response_b64:
        raise SAMLValidationError('Missing SAMLResponse')
    try:
        xml_bytes = base64.b64decode(saml_response_b64)
    except Exception as exc:
        raise SAMLValidationError('Invalid base64 SAMLResponse') from exc

    root = _safe_parse_xml(xml_bytes)

    # Check Response status
    status_code_el = root.find(f'.//{{{NS_SAMLP}}}StatusCode')
    if status_code_el is not None:
        status_val = status_code_el.attrib.get('Value', '')
        if status_val and not status_val.endswith(':Success'):
            raise SAMLValidationError(f'SAML authentication failed with status {status_val}')

    # Validate InResponseTo
    if expected_in_response_to:
        in_response_to = root.attrib.get('InResponseTo', '')
        if not in_response_to:
            subj_conf = root.find(f'.//{{{NS_SAML}}}SubjectConfirmationData')
            if subj_conf is not None:
                in_response_to = subj_conf.attrib.get('InResponseTo', '')
        if not in_response_to or not secrets.compare_digest(in_response_to, expected_in_response_to):
            raise SAMLValidationError('SAML InResponseTo mismatch')

    # Signature verification
    if signature_verifier is not None:
        if not signature_verifier(xml_bytes, root, idp):
            raise SAMLValidationError('SAML signature verification failed')
    else:
        _verify_xml_signature(root, idp)

    assertion = root.find(f'{{{NS_SAML}}}Assertion')
    if assertion is None:
        raise SAMLValidationError('SAML Response contains no Assertion')

    # Issuer validation
    issuer_el = assertion.find(f'{{{NS_SAML}}}Issuer')
    if issuer_el is None:
        issuer_el = root.find(f'{{{NS_SAML}}}Issuer')
    issuer = (issuer_el.text or '').strip() if issuer_el is not None else ''
    expected_issuer = idp.entity_id or idp.issuer
    if expected_issuer and issuer != expected_issuer:
        raise SAMLValidationError(f'SAML Issuer mismatch: got {issuer!r}')
    if not issuer:
        raise SAMLValidationError('SAML Assertion missing Issuer')

    # Conditions: NotBefore / NotOnOrAfter / Audience
    conditions = assertion.find(f'{{{NS_SAML}}}Conditions')
    if conditions is None:
        raise SAMLValidationError('SAML Assertion missing Conditions')

    now = datetime.now(dt_timezone.utc)
    not_before = conditions.attrib.get('NotBefore')
    if not_before:
        if now + _CLOCK_SKEW < _parse_iso_utc(not_before):
            raise SAMLValidationError('SAML Assertion is not yet valid (NotBefore)')

    not_on_or_after = conditions.attrib.get('NotOnOrAfter')
    if not not_on_or_after:
        raise SAMLValidationError('SAML Assertion missing NotOnOrAfter')
    if now - _CLOCK_SKEW >= _parse_iso_utc(not_on_or_after):
        raise SAMLValidationError('SAML Assertion has expired (NotOnOrAfter)')

    audiences = [
        (el.text or '').strip()
        for el in conditions.findall(f'.//{{{NS_SAML}}}Audience')
        if (el.text or '').strip()
    ]
    if expected_audience and expected_audience not in audiences:
        raise SAMLValidationError(f'SAML Audience mismatch: expected {expected_audience!r}')

    # Subject / NameID
    name_id_el = assertion.find(f'.//{{{NS_SAML}}}NameID')
    name_id = (name_id_el.text or '').strip() if name_id_el is not None else ''
    if not name_id:
        raise SAMLValidationError('SAML Assertion missing NameID')

    # Attributes
    attributes: dict[str, list[str]] = {}
    for attr_el in assertion.findall(f'.//{{{NS_SAML}}}Attribute'):
        attr_name = attr_el.attrib.get('Name', '').strip()
        if not attr_name:
            continue
        values = [
            (val_el.text or '').strip()
            for val_el in attr_el.findall(f'{{{NS_SAML}}}AttributeValue')
            if (val_el.text or '').strip()
        ]
        attributes[attr_name] = values

    email = (attributes.get('email') or attributes.get('mail') or [name_id if '@' in name_id else ''])[0]
    first_name = (attributes.get('given_name') or attributes.get('firstName') or [''])[0]
    last_name = (attributes.get('family_name') or attributes.get('lastName') or [''])[0]

    role_claim = idp.role_claim or 'role'
    raw_roles = attributes.get(role_claim, [])

    return {
        'issuer': issuer,
        'name_id': name_id,
        'email': email,
        'first_name': first_name,
        'last_name': last_name,
        'roles': raw_roles,
        'attributes': attributes,
    }


def provision_saml_user(assertion_data: dict, idp: TenantIdentityProvider):
    """Create or update a Django user and TenantMembership from a validated SAML assertion."""
    issuer = assertion_data['issuer']
    name_id = assertion_data['name_id']
    raw_roles = assertion_data.get('roles') or []

    mapped_role = ''
    role_mapping = idp.role_mapping or {}
    if role_mapping:
        for candidate in raw_roles:
            if candidate in role_mapping:
                mapped_role = normalize_role(role_mapping[candidate])
                if mapped_role:
                    break
    elif raw_roles:
        mapped_role = normalize_role(raw_roles[0])

    canonical_role = mapped_role or ROLE_VIEWER
    is_admin = canonical_role == 'zentinelle_admin'

    username = 'saml_' + hashlib.sha256((issuer + '\0' + name_id).encode()).hexdigest()
    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            'email': assertion_data.get('email', ''),
            'first_name': assertion_data.get('first_name', ''),
            'last_name': assertion_data.get('last_name', ''),
            'is_staff': is_admin,
            'is_active': True,
        },
    )
    if not created:
        user.email = assertion_data.get('email', user.email)
        user.first_name = assertion_data.get('first_name', user.first_name)
        user.last_name = assertion_data.get('last_name', user.last_name)
        user.is_staff = is_admin
        user.is_superuser = False
        user.save(update_fields=['email', 'first_name', 'last_name', 'is_staff', 'is_superuser'])
    else:
        user.set_unusable_password()
        user.save(update_fields=['password'])

    assign_role(user, canonical_role)
    TenantMembership.objects.update_or_create(
        user_id=str(user.pk),
        tenant_id=idp.tenant_id,
        defaults={
            'role': canonical_role,
            'is_active': True,
        },
    )
    return user, canonical_role
