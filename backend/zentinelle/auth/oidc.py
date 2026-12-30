"""
Lightweight OIDC client for standalone and multi-tenant Zentinelle deployments.

Implements the Authorization Code + PKCE flow:
1. /api/zentinelle/v1/auth/oidc/login[?tenant_id=...]  -> redirect to provider
2. /api/zentinelle/v1/auth/oidc/callback               -> exchange code, create session

Supports RS256, ES256, and PS256 ID token verification (rejecting ``none`` and
symmetric ``HS*`` algorithms), per-tenant ``TenantIdentityProvider`` configs,
and backwards-compatible env-var ``OIDC_*`` configuration.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
from django.contrib.auth import get_user_model, login
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views import View

logger = logging.getLogger(__name__)
User = get_user_model()

_discovery_cache = {}

ALLOWED_OIDC_ALGORITHMS = frozenset({'RS256', 'ES256', 'PS256'})

_VALID_SHORT_ROLES = (
    'admin',
    'operator',
    'security_policy_author',
    'approver',
    'incident_responder',
    'finops_analyst',
    'auditor',
    'viewer',
)


def _get_config(tenant_id: str = None):
    if tenant_id:
        from zentinelle.models.identity import TenantIdentityProvider
        idp = TenantIdentityProvider.objects.filter(
            tenant_id=tenant_id,
            protocol=TenantIdentityProvider.Protocol.OIDC,
            enabled=True,
        ).first()
        if idp is not None:
            return {
                'discovery_url': idp.discovery_url,
                'client_id': idp.client_id,
                'client_secret': idp.client_secret,
                'redirect_uri': os.environ.get('OIDC_REDIRECT_URI', ''),
                'scopes': os.environ.get('OIDC_SCOPES', 'openid email profile'),
                'tenant_claim': idp.tenant_claim or 'org_id',
                'role_claim': idp.role_claim or 'role',
                'groups_claim': os.environ.get('OIDC_GROUPS_CLAIM', 'cognito:groups'),
                'group_role_mapping': idp.role_mapping or '',
                'default_role': os.environ.get('OIDC_DEFAULT_ROLE', ''),
                'expected_tenant': idp.tenant_id,
                'post_login_url': os.environ.get('OIDC_POST_LOGIN_URL', '/'),
                'issuer_override': idp.issuer or '',
                'require_mfa': idp.require_mfa,
                'from_tenant_idp': True,
            }

    return {
        'discovery_url': os.environ.get('OIDC_DISCOVERY_URL', ''),
        'client_id': os.environ.get('OIDC_CLIENT_ID', ''),
        'client_secret': os.environ.get('OIDC_CLIENT_SECRET', ''),
        'redirect_uri': os.environ.get('OIDC_REDIRECT_URI', ''),
        'scopes': os.environ.get('OIDC_SCOPES', 'openid email profile'),
        'tenant_claim': os.environ.get('OIDC_TENANT_CLAIM', 'org_id'),
        'role_claim': os.environ.get('OIDC_ROLE_CLAIM', 'role'),
        'groups_claim': os.environ.get('OIDC_GROUPS_CLAIM', 'cognito:groups'),
        'group_role_mapping': os.environ.get('OIDC_GROUP_ROLE_MAPPING', ''),
        'default_role': os.environ.get('OIDC_DEFAULT_ROLE', ''),
        'expected_tenant': os.environ.get('OIDC_EXPECTED_TENANT', ''),
        'post_login_url': os.environ.get('OIDC_POST_LOGIN_URL', '/'),
        'issuer_override': '',
        'require_mfa': False,
        'from_tenant_idp': False,
    }


def _identity_role(claims: dict, config: dict) -> str:
    """Map validated group claims; configured allowlists must fail closed."""
    raw_mapping = config.get('group_role_mapping', '')
    if raw_mapping:
        if isinstance(raw_mapping, dict):
            mapping = raw_mapping
        else:
            try:
                mapping = json.loads(raw_mapping)
            except (TypeError, ValueError) as exc:
                raise ValueError('Invalid OIDC group role mapping') from exc
        if (not isinstance(mapping, dict) or not mapping
                or any(not isinstance(group, str) or not group or role not in _VALID_SHORT_ROLES
                       for group, role in mapping.items())):
            raise ValueError('Invalid OIDC group role mapping')
        groups = claims.get(config.get('groups_claim', 'cognito:groups'), [])
        if not isinstance(groups, list) or any(not isinstance(group, str) for group in groups):
            raise ValueError('Invalid OIDC groups claim')
        for role in _VALID_SHORT_ROLES:
            if any(mapping.get(group) == role for group in groups):
                return role
        # Opt-in base role for identities in no mapped group. Never admin:
        # admin only ever comes from a mapped group.
        default_role = config.get('default_role', '')
        if default_role:
            if default_role not in _VALID_SHORT_ROLES or default_role == 'admin':
                raise ValueError('Invalid OIDC default role')
            return default_role
        raise ValueError('Identity has no authorized group')
    role = claims.get(config['role_claim'], '')
    return role if isinstance(role, str) else ''


def _jwk_to_key(jwk_dict: dict, alg: str):
    """Construct a PyJWT key object from a JWK dict for RS256, ES256, or PS256."""
    kty = (jwk_dict.get('kty') or '').upper()
    if alg == 'ES256' or kty == 'EC':
        if kty and kty != 'EC':
            raise ValueError(f'JWK kty={kty} incompatible with alg={alg}')
        return jwt.algorithms.ECAlgorithm.from_jwk(jwk_dict)
    if alg in ('RS256', 'PS256') or kty == 'RSA':
        if kty and kty != 'RSA':
            raise ValueError(f'JWK kty={kty} incompatible with alg={alg}')
        return jwt.algorithms.RSAAlgorithm.from_jwk(jwk_dict)
    raise ValueError(f'Unsupported JWK key type: {kty}')


def _cached_document(url: str, refresh: bool = False) -> dict:
    cached = _discovery_cache.get(url)
    if not refresh and cached and cached[0] > time.monotonic():
        return cached[1]
    response = httpx.get(url, timeout=10.0)
    response.raise_for_status()
    data = response.json()
    _discovery_cache[url] = (time.monotonic() + 300, data)
    return data


def _discover(discovery_url: str) -> dict:
    return _cached_document(discovery_url)


def _get_jwks(jwks_uri: str, refresh: bool = False) -> dict:
    return _cached_document(jwks_uri, refresh=refresh)


class OIDCLoginView(View):
    """Redirect to the OIDC provider's authorization endpoint."""

    def get(self, request):
        tenant_id = request.GET.get('tenant_id', '').strip() or None
        config = _get_config(tenant_id=tenant_id)
        if not config['discovery_url'] or not config['client_id']:
            return JsonResponse({'error': 'OIDC not configured'}, status=501)

        discovery = _discover(config['discovery_url'])
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        request.session['oidc_verifier'] = verifier
        request.session['oidc_started_at'] = time.time()
        request.session['oidc_state'] = state
        request.session['oidc_nonce'] = nonce
        if tenant_id:
            request.session['oidc_tenant_id'] = tenant_id
        else:
            request.session.pop('oidc_tenant_id', None)

        params = {
            'response_type': 'code',
            'client_id': config['client_id'],
            'redirect_uri': config['redirect_uri'],
            'scope': config['scopes'],
            'state': state,
            'nonce': nonce,
            'code_challenge_method': 'S256',
            'code_challenge': base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode(),
        }

        auth_url = f"{discovery['authorization_endpoint']}?{urlencode(params)}"
        return redirect(auth_url)


class OIDCCallbackView(View):
    """Handle the OIDC callback: exchange code, validate token, create session."""

    def get(self, request):
        tenant_id = (
            request.session.pop('oidc_tenant_id', '')
            or request.GET.get('tenant_id', '').strip()
            or None
        )
        config = _get_config(tenant_id=tenant_id)
        error = request.GET.get('error')
        if error:
            return JsonResponse({'error': error, 'description': request.GET.get('error_description', '')}, status=400)

        code = request.GET.get('code', '')
        state = request.GET.get('state', '')

        expected_state = request.session.pop('oidc_state', '')
        expected_nonce = request.session.pop('oidc_nonce', '')
        verifier = request.session.pop('oidc_verifier', '')
        started = request.session.pop('oidc_started_at', 0)
        if (not code or not state or not expected_state or not verifier
                or not secrets.compare_digest(state, expected_state)
                or time.time() - started > 600):
            return JsonResponse({'error': 'Invalid state parameter'}, status=400)

        discovery = _discover(config['discovery_url'])

        token_resp = httpx.post(
            discovery['token_endpoint'],
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'code_verifier': verifier,
                'redirect_uri': config['redirect_uri'],
                'client_id': config['client_id'],
                'client_secret': config['client_secret'],
            },
            timeout=10.0,
        )

        if token_resp.status_code != 200:
            logger.warning('OIDC token exchange failed with status %s', token_resp.status_code)
            return JsonResponse({'error': 'Token exchange failed'}, status=400)

        tokens = token_resp.json()
        id_token = tokens.get('id_token', '')

        try:
            claims = self._validate_id_token(id_token, config, discovery)
        except Exception as e:
            logger.warning('OIDC token validation failed: %s', e)
            return JsonResponse({'error': 'Token validation failed'}, status=400)

        nonce = claims.get('nonce', '')
        if not expected_nonce or not isinstance(nonce, str) or not secrets.compare_digest(nonce, expected_nonce):
            return JsonResponse({'error': 'Nonce mismatch'}, status=400)

        try:
            user = self._provision_user(claims, config)
        except ValueError:
            return JsonResponse({'error': 'Identity is not authorized for this deployment'}, status=403)
        if not user.is_active:
            return JsonResponse({'error': 'Account is disabled'}, status=403)
        login(request, user)

        resolved_tenant = config.get('expected_tenant') or claims.get(config['tenant_claim'], '')
        if resolved_tenant:
            request.session['active_tenant_id'] = str(resolved_tenant)

        request.session.pop('oidc_state', None)
        request.session.pop('oidc_nonce', None)

        return redirect(config['post_login_url'])

    def _validate_id_token(self, id_token: str, config: dict, discovery: dict) -> dict:
        header = jwt.get_unverified_header(id_token)
        alg = header.get('alg', '')
        if not isinstance(alg, str) or alg not in ALLOWED_OIDC_ALGORITHMS:
            raise ValueError(f'Unsupported or disallowed JWT algorithm: {alg!r}')

        kid = header.get('kid')
        jwks = _get_jwks(discovery['jwks_uri'])

        key = None
        for k in jwks.get('keys', []):
            if k.get('kid') == kid:
                key = _jwk_to_key(k, alg)
                break

        if key is None:
            for k in _get_jwks(discovery['jwks_uri'], refresh=True).get('keys', []):
                if k.get('kid') == kid:
                    key = _jwk_to_key(k, alg)
                    break
        if key is None:
            raise ValueError(f'No matching JWK for kid={kid}')

        expected_issuer = config.get('issuer_override') or discovery['issuer']
        claims = jwt.decode(
            id_token,
            key=key,
            algorithms=[alg],
            audience=config['client_id'],
            issuer=expected_issuer,
            options={'require': ['iss', 'sub', 'aud', 'exp', 'iat', 'nonce']},
        )
        if isinstance(claims['aud'], list) and len(claims['aud']) > 1:
            if claims.get('azp') != config['client_id']:
                raise ValueError('Invalid authorized party')
        if not isinstance(claims['sub'], str) or not claims['sub']:
            raise ValueError('Missing subject')
        return claims

    def _provision_user(self, claims: dict, config: dict):
        from zentinelle.auth.roles import (ROLE_VIEWER, assign_role,
                                           normalize_role)
        from zentinelle.models.identity import TenantMembership

        email = claims.get('email', '')
        sub = claims.get('sub', '')

        # Extract tenant and role from claims using configured claim names
        claim_tenant_id = claims.get(config['tenant_claim'], '')
        role = _identity_role(claims, config)

        issuer = claims.get('iss', '')
        if not issuer or not sub:
            raise ValueError('Issuer and subject are required')
        if claim_tenant_id and not config.get('expected_tenant'):
            raise ValueError('Configure OIDC_EXPECTED_TENANT before accepting tenant-bearing identities')
        if config.get('expected_tenant'):
            # When using a per-tenant IdP, allow either matching claim or absent tenant claim
            if claim_tenant_id and claim_tenant_id != config['expected_tenant']:
                raise ValueError('Tenant is not authorized')
            if not config.get('from_tenant_idp') and claim_tenant_id != config['expected_tenant']:
                raise ValueError('Tenant is not authorized')
        tenant_id = config.get('expected_tenant') or claim_tenant_id
        is_admin = role == 'admin'

        # Email is a profile attribute, never an account-linking credential.
        username = 'oidc_' + hashlib.sha256((issuer + '\0' + sub).encode()).hexdigest()
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'first_name': claims.get('given_name', ''),
                'last_name': claims.get('family_name', ''),
                'is_staff': is_admin,
                'is_active': True,
            },
        )

        if not created:
            user.email = email
            user.first_name = claims.get('given_name', user.first_name)
            user.last_name = claims.get('family_name', user.last_name)
            user.is_staff = is_admin
            user.is_superuser = False
            user.save(update_fields=['email', 'first_name', 'last_name', 'is_staff', 'is_superuser'])

        canonical_role = normalize_role(role) or ROLE_VIEWER
        assign_role(user, canonical_role)

        if tenant_id:
            TenantMembership.objects.update_or_create(
                user_id=str(user.pk),
                tenant_id=str(tenant_id),
                defaults={
                    'role': canonical_role,
                    'is_active': True,
                },
            )

        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
            logger.info('OIDC: provisioned new user %s (tenant=%s, role=%s)', username, tenant_id, canonical_role)

        return user
