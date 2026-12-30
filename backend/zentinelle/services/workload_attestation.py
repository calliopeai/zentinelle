"""
Cryptographic workload attestation service for secretless agent registration.

Supports three workload attestation methods:
1. ``k8s_sa``: Kubernetes projected ServiceAccount JWT (OIDC/JWKS RS256/ES256/PS256)
2. ``spiffe_jwt``: SPIFFE / SPIRE JWT-SVID (JWKS RS256/ES256/PS256, spiffe:// sub)
3. ``aws_sts``: AWS IAM STS GetCallerIdentity presigned request attestation
"""
import fnmatch
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

import httpx
import jwt

from zentinelle.auth.oidc import ALLOWED_OIDC_ALGORITHMS, _jwk_to_key
from zentinelle.models import TenantConfig

logger = logging.getLogger(__name__)


class AttestationError(ValueError):
    """Raised when cryptographic workload attestation fails."""


@dataclass
class AttestationResult:
    valid: bool
    method: str
    tenant_id: str
    workload_id: str
    claims: dict = field(default_factory=dict)


def _load_jwks(jwks_config: dict) -> dict:
    if 'jwks' in jwks_config and isinstance(jwks_config['jwks'], dict):
        return jwks_config['jwks']
    jwks_uri = jwks_config.get('jwks_uri', '')
    if not jwks_uri:
        raise AttestationError('No JWKS or jwks_uri configured for JWT attestation')
    resp = httpx.get(jwks_uri, timeout=10.0)
    resp.raise_for_status()
    return resp.json()


def _verify_jwt_with_jwks(token: str, trust: dict) -> dict:
    if not token or not isinstance(token, str):
        raise AttestationError('Missing attestation JWT token')
    try:
        header = jwt.get_unverified_header(token)
    except Exception as exc:
        raise AttestationError(f'Invalid JWT header: {exc}') from exc

    alg = header.get('alg', '')
    if alg not in ALLOWED_OIDC_ALGORITHMS:
        raise AttestationError(f'Unsupported or disallowed JWT algorithm: {alg!r}')

    kid = header.get('kid')
    jwks = _load_jwks(trust)
    key = None
    for jwk_entry in jwks.get('keys', []):
        if kid is None or jwk_entry.get('kid') == kid:
            key = _jwk_to_key(jwk_entry, alg)
            break
    if key is None:
        raise AttestationError(f'No matching JWK found for kid={kid!r}')

    decode_kwargs = {
        'key': key,
        'algorithms': [alg],
        'options': {'require': ['exp', 'aud']},
    }
    if trust.get('audience'):
        decode_kwargs['audience'] = trust['audience']
    else:
        decode_kwargs['options']['verify_aud'] = False

    if trust.get('issuer'):
        decode_kwargs['issuer'] = trust['issuer']

    try:
        return jwt.decode(token, **decode_kwargs)
    except Exception as exc:
        raise AttestationError(f'JWT attestation verification failed: {exc}') from exc


def _default_aws_sts_verifier(url: str, headers: dict, method: str) -> dict:
    """Execute the presigned STS GetCallerIdentity request against AWS STS."""
    resp = httpx.request(method, url, headers=headers, timeout=10.0)
    if resp.status_code != 200:
        raise AttestationError(f'AWS STS GetCallerIdentity rejected with HTTP {resp.status_code}')

    content_type = resp.headers.get('content-type', '')
    if 'json' in content_type:
        data = resp.json()
        result = (
            data.get('GetCallerIdentityResponse', {})
            .get('GetCallerIdentityResult', {})
        )
        return {
            'Account': result.get('Account', ''),
            'Arn': result.get('Arn', ''),
            'UserId': result.get('UserId', ''),
        }

    # Default AWS STS XML response
    root = ET.fromstring(resp.content)
    out = {}
    for field_name in ('Account', 'Arn', 'UserId'):
        el = root.find(f'.//{{*}}{field_name}')
        if el is None:
            el = root.find(f'.//{field_name}')
        out[field_name] = (el.text or '').strip() if el is not None else ''
    return out


class WorkloadAttestationService:
    """Verifies cryptographic workload identity proofs for agent registration."""

    def __init__(self, aws_verifier: Optional[Callable] = None):
        self._aws_verifier = aws_verifier or _default_aws_sts_verifier

    def _get_trust_config(self, tenant_id: str, method: str, trust_config: Optional[dict] = None) -> dict:
        if trust_config is not None:
            return trust_config
        if not tenant_id:
            raise AttestationError('tenant_id is required for workload attestation')
        tc = TenantConfig.objects.filter(tenant_id=tenant_id).first()
        if tc is None:
            raise AttestationError(f'No workload attestation trust config for tenant {tenant_id}')
        wa = (tc.settings or {}).get('workload_attestation', {})
        method_cfg = wa.get(method)
        if not isinstance(method_cfg, dict) or not method_cfg.get('enabled', True):
            raise AttestationError(f'Workload attestation method {method!r} is not enabled for tenant {tenant_id}')
        return method_cfg

    def verify(
        self,
        attestation: dict,
        tenant_id: str = None,
        trust_config: Optional[dict] = None,
    ) -> AttestationResult:
        if not isinstance(attestation, dict):
            raise AttestationError('Attestation payload must be an object')
        method = str(attestation.get('method', '')).strip().lower()
        resolved_tenant = str(tenant_id or attestation.get('tenant_id', '')).strip()
        if not resolved_tenant:
            raise AttestationError('tenant_id is required for workload attestation')

        trust = self._get_trust_config(resolved_tenant, method, trust_config=trust_config)

        if method == 'k8s_sa':
            return self._verify_k8s_sa(attestation, resolved_tenant, trust)
        if method == 'spiffe_jwt':
            return self._verify_spiffe_jwt(attestation, resolved_tenant, trust)
        if method == 'aws_sts':
            return self._verify_aws_sts(attestation, resolved_tenant, trust)
        raise AttestationError(f'Unsupported attestation method: {method!r}')

    def _verify_k8s_sa(self, attestation: dict, tenant_id: str, trust: dict) -> AttestationResult:
        claims = _verify_jwt_with_jwks(attestation.get('token', ''), trust)

        k8s_block = claims.get('kubernetes.io') if isinstance(claims.get('kubernetes.io'), dict) else {}
        namespace = (
            k8s_block.get('namespace')
            or claims.get('kubernetes.io/namespace')
            or ''
        )
        sa_block = k8s_block.get('serviceaccount') if isinstance(k8s_block.get('serviceaccount'), dict) else {}
        service_account = (
            sa_block.get('name')
            or claims.get('kubernetes.io/serviceaccount/name')
            or ''
        )
        if not namespace or not service_account:
            raise AttestationError('Kubernetes ServiceAccount JWT missing namespace or serviceaccount name')

        allowed_ns = trust.get('allowed_namespaces') or []
        if allowed_ns and namespace not in allowed_ns:
            raise AttestationError(f'Namespace {namespace!r} is not allowed')

        allowed_sas = trust.get('allowed_service_accounts') or []
        if allowed_sas and service_account not in allowed_sas and f'{namespace}/{service_account}' not in allowed_sas:
            raise AttestationError(f'ServiceAccount {namespace}/{service_account} is not allowed')

        return AttestationResult(
            valid=True,
            method='k8s_sa',
            tenant_id=tenant_id,
            workload_id=f'k8s:{namespace}/{service_account}',
            claims=claims,
        )

    def _verify_spiffe_jwt(self, attestation: dict, tenant_id: str, trust: dict) -> AttestationResult:
        claims = _verify_jwt_with_jwks(attestation.get('token', ''), trust)
        sub = claims.get('sub', '')
        if not isinstance(sub, str) or not sub.startswith('spiffe://'):
            raise AttestationError('SPIFFE JWT-SVID subject must start with spiffe://')

        parsed = urlparse(sub)
        trust_domain = parsed.netloc
        expected_domain = trust.get('trust_domain', '')
        if expected_domain and trust_domain != expected_domain:
            raise AttestationError(f'SPIFFE trust domain {trust_domain!r} does not match {expected_domain!r}')

        allowed_ids = trust.get('allowed_spiffe_ids') or []
        if allowed_ids and not any(fnmatch.fnmatch(sub, pat) for pat in allowed_ids):
            raise AttestationError(f'SPIFFE ID {sub!r} is not allowed')

        return AttestationResult(
            valid=True,
            method='spiffe_jwt',
            tenant_id=tenant_id,
            workload_id=sub,
            claims=claims,
        )

    def _verify_aws_sts(self, attestation: dict, tenant_id: str, trust: dict) -> AttestationResult:
        url = str(attestation.get('url', '')).strip()
        method = str(attestation.get('http_method', 'POST')).strip().upper()
        headers = attestation.get('headers') or {}
        if not url:
            raise AttestationError('AWS STS attestation requires a presigned GetCallerIdentity URL')
        if method not in ('GET', 'POST'):
            raise AttestationError(f'Unsupported HTTP method for AWS STS attestation: {method!r}')

        parsed = urlparse(url)
        host = (parsed.hostname or '').lower()
        if parsed.scheme != 'https' or not (
            host == 'sts.amazonaws.com'
            or (host.startswith('sts.') and host.endswith('.amazonaws.com'))
        ):
            raise AttestationError('AWS STS attestation URL must target an official AWS STS HTTPS endpoint')

        query = parse_qs(parsed.query)
        action = (query.get('Action') or [''])[0]
        if action != 'GetCallerIdentity':
            raise AttestationError('AWS STS attestation URL must have Action=GetCallerIdentity')

        has_sigv4_header = any(k.lower() == 'authorization' and 'AWS4-HMAC-SHA256' in str(v) for k, v in headers.items())
        has_sigv4_query = 'X-Amz-Signature' in query
        if not (has_sigv4_header or has_sigv4_query):
            raise AttestationError('AWS STS attestation request must carry a SigV4 signature')

        identity = self._aws_verifier(url, headers, method)
        account = str(identity.get('Account', '')).strip()
        arn = str(identity.get('Arn', '')).strip()
        if not account or not arn:
            raise AttestationError('AWS STS GetCallerIdentity returned incomplete identity')

        allowed_accounts = [str(a) for a in (trust.get('allowed_accounts') or [])]
        if allowed_accounts and account not in allowed_accounts:
            raise AttestationError(f'AWS account {account!r} is not allowed')

        allowed_arns = trust.get('allowed_arn_patterns') or []
        if allowed_arns and not any(fnmatch.fnmatch(arn, pat) for pat in allowed_arns):
            raise AttestationError(f'AWS ARN {arn!r} does not match allowed patterns')

        return AttestationResult(
            valid=True,
            method='aws_sts',
            tenant_id=tenant_id,
            workload_id=arn,
            claims=identity,
        )
