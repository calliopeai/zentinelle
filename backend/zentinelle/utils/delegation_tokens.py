"""Cryptographic multi-agent delegation tokens (#581).

Issues and verifies HMAC-SHA256 signed delegation tokens via Django's
TimestampSigner so a parent agent can grant an attenuated, tenant-bound
delegation scope to a sub-agent without trusting caller-supplied claims.
"""
import json
import time
from typing import Any, Dict, List, Optional

from django.core import signing

SIGNING_SALT = 'agent-delegation-v1'
TRUST_LEVELS = ('restricted', 'standard', 'trusted', 'root')
DEFAULT_TTL_SECONDS = 300
MAX_TTL_SECONDS = 3600


class DelegationTokenError(ValueError):
    """Raised when a delegation token is malformed, tampered, expired, or wrong-tenant."""


def issue_delegation_token(
    *,
    tenant_id: str,
    parent_agent_id: str,
    child_agent_id: str = '',
    parent_trust_level: str = 'standard',
    max_depth: int = 3,
    delegation_chain: Optional[List[str]] = None,
    allowed_tools: Optional[List[str]] = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    delegation_depth: Optional[int] = None,
    policy_id: Optional[str] = None,
) -> str:
    """Mint a signed, tenant-bound delegation token for a sub-agent."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise DelegationTokenError('tenant_id must be a non-empty string')
    if not isinstance(parent_agent_id, str) or not parent_agent_id.strip():
        raise DelegationTokenError('parent_agent_id must be a non-empty string')
    if not isinstance(child_agent_id, str):
        raise DelegationTokenError('child_agent_id must be a string')
    if parent_trust_level not in TRUST_LEVELS:
        raise DelegationTokenError(
            f"Invalid parent_trust_level '{parent_trust_level}'; "
            f"must be one of {', '.join(TRUST_LEVELS)}"
        )
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0:
        raise DelegationTokenError('max_depth must be a non-negative integer')
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or ttl_seconds <= 0:
        raise DelegationTokenError('ttl_seconds must be a positive number')

    if delegation_chain is None:
        chain: List[str] = []
    else:
        if not isinstance(delegation_chain, list) or not all(
            isinstance(item, str) and item for item in delegation_chain
        ):
            raise DelegationTokenError('delegation_chain must be a list of non-empty strings')
        chain = list(delegation_chain)

    if delegation_depth is None:
        depth = len(chain) + 1
    else:
        if isinstance(delegation_depth, bool) or not isinstance(delegation_depth, int) or delegation_depth < 0:
            raise DelegationTokenError('delegation_depth must be a non-negative integer')
        depth = delegation_depth

    if allowed_tools is not None:
        if not isinstance(allowed_tools, list) or not all(
            isinstance(tool, str) and tool for tool in allowed_tools
        ):
            raise DelegationTokenError('allowed_tools must be a list of non-empty strings')
        tools: Optional[List[str]] = list(allowed_tools)
    else:
        tools = None

    now = time.time()
    exp = int(now + ttl_seconds) if isinstance(ttl_seconds, int) else now + ttl_seconds

    payload: Dict[str, Any] = {
        'tenant_id': str(tenant_id),
        'parent_agent_id': parent_agent_id,
        'child_agent_id': child_agent_id,
        'parent_trust_level': parent_trust_level,
        'delegation_depth': depth,
        'max_depth': max_depth,
        'delegation_chain': chain,
        'allowed_tools': tools,
        'exp': exp,
    }
    if policy_id is not None:
        payload['policy_id'] = str(policy_id)

    raw_json = json.dumps(payload, separators=(',', ':'), sort_keys=True)
    encoded = signing.b64_encode(raw_json.encode('utf-8')).decode('ascii')
    signer = signing.TimestampSigner(salt=SIGNING_SALT)
    return signer.sign(encoded)


def verify_delegation_token(
    token: str,
    *,
    expected_tenant_id: str,
    max_age: Optional[int] = None,
) -> Dict[str, Any]:
    """Verify a delegation token's signature, expiry, and tenant binding."""
    if not isinstance(token, str) or not token:
        raise DelegationTokenError('Delegation token must be a non-empty string')
    if not isinstance(expected_tenant_id, str) or not expected_tenant_id.strip():
        raise DelegationTokenError('expected_tenant_id must be a non-empty string')

    signer = signing.TimestampSigner(salt=SIGNING_SALT)
    try:
        unsigned = signer.unsign(token, max_age=max_age)
    except signing.SignatureExpired as exc:
        raise DelegationTokenError('Delegation token has expired') from exc
    except signing.BadSignature as exc:
        raise DelegationTokenError('Delegation token signature is invalid') from exc

    try:
        decoded = signing.b64_decode(unsigned.encode('ascii'))
        claims = json.loads(decoded.decode('utf-8'))
    except Exception as exc:
        raise DelegationTokenError('Delegation token payload is malformed') from exc

    if not isinstance(claims, dict):
        raise DelegationTokenError('Delegation token payload must be a JSON object')

    exp = claims.get('exp')
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise DelegationTokenError('Delegation token is missing a valid exp claim')
    if time.time() > exp:
        raise DelegationTokenError('Delegation token has expired')

    token_tenant = claims.get('tenant_id')
    if not isinstance(token_tenant, str) or token_tenant != str(expected_tenant_id):
        raise DelegationTokenError('Delegation token tenant does not match expected tenant')

    parent_agent_id = claims.get('parent_agent_id')
    if not isinstance(parent_agent_id, str) or not parent_agent_id:
        raise DelegationTokenError('Delegation token is missing parent_agent_id')

    trust_level = claims.get('parent_trust_level', 'standard')
    if trust_level not in TRUST_LEVELS:
        raise DelegationTokenError('Delegation token contains an invalid parent_trust_level')

    depth = claims.get('delegation_depth')
    if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
        raise DelegationTokenError('Delegation token contains an invalid delegation_depth')

    max_depth = claims.get('max_depth')
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0:
        raise DelegationTokenError('Delegation token contains an invalid max_depth')

    chain = claims.get('delegation_chain')
    if not isinstance(chain, list) or not all(isinstance(item, str) for item in chain):
        raise DelegationTokenError('Delegation token contains an invalid delegation_chain')

    allowed_tools = claims.get('allowed_tools')
    if allowed_tools is not None and (
        not isinstance(allowed_tools, list) or not all(isinstance(item, str) for item in allowed_tools)
    ):
        raise DelegationTokenError('Delegation token contains invalid allowed_tools')

    return claims
