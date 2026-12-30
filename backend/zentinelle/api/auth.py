"""
API Key authentication for Zentinelle agent-facing endpoints.

Supports API keys:
- sk_agent_...   : AgentEndpoint keys (for spawned agents like labs/notebooks)
- sk_service_... : platform-level service keys, used by another Calliope
                   service (Astrolift) calling on behalf of a tenant

Note: Deployment key auth (sk_deploy_) has been removed in standalone mode.
Deployment operations are handled by the client-cove integration layer.
"""
import time

from django.core.cache import cache
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone
from rest_framework import authentication, exceptions

from zentinelle.auth.mode import is_open_mode
from zentinelle.models import (AgentEndpoint, APIKey, AstroliftInstall,
                               GatewayCredential)
from zentinelle.utils.api_keys import KeyPrefixes

DEFAULT_STANDALONE_TENANT_ID = '00000000-0000-0000-0000-000000000001'


def _get_client_ip(request) -> str:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '').strip()


def _enforce_api_key_controls(request, record: APIKey):
    """Enforce APIKey allowed_ips CIDR allowlist (403) and rate_limit (429)."""
    allowed_ips = getattr(record, 'allowed_ips', None)
    if isinstance(allowed_ips, (list, tuple)) and allowed_ips:
        client_ip = _get_client_ip(request)
        if not record.is_ip_allowed(client_ip):
            raise exceptions.PermissionDenied('IP address is not allowed for this API key')

    rate_limit = getattr(record, 'rate_limit', None)
    if isinstance(rate_limit, int) and not isinstance(rate_limit, bool) and rate_limit > 0:
        bucket = int(time.time() // 60)
        cache_key = f'zentinelle:apikey_rl:{record.pk}:{bucket}'
        count = cache.get(cache_key, 0) + 1
        cache.set(cache_key, count, timeout=65)
        if count > rate_limit:
            raise exceptions.Throttled(detail='API key rate limit exceeded')


def resolve_user_tenant_id(user, request=None):
    """Resolve active tenant_id for a portal Django user.

    - If the user has active TenantMembership rows:
        1. Honor request.session['active_tenant_id'] (or user._active_tenant_id)
           ONLY if it matches an active membership for this user.
        2. Otherwise return their default (or first) active membership tenant_id.
    - If the user has TenantMembership rows and NONE are active, return None
      (fail closed for deprovisioned multi-tenant users).
    - If the user has NO TenantMembership rows at all, fall back to the
      standalone single-tenant default for backwards compatibility.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return None

    pk = getattr(user, 'pk', None)
    if pk:
        from zentinelle.models.identity import TenantMembership
        try:
            memberships = list(
                TenantMembership.objects.filter(user_id=str(pk)).order_by('-is_default', 'created_at')
            )
        except (OperationalError, ProgrammingError):
            memberships = []
        if memberships:
            active_memberships = [m for m in memberships if m.is_active]
            if not active_memberships:
                return None
            active_ids = {m.tenant_id for m in active_memberships}
            session_tenant = None
            if request is not None and hasattr(request, 'session'):
                session_tenant = request.session.get('active_tenant_id')
            if not session_tenant:
                session_tenant = getattr(user, '_active_tenant_id', None)
            if session_tenant and str(session_tenant) in active_ids:
                return str(session_tenant)
            return active_memberships[0].tenant_id

    return DEFAULT_STANDALONE_TENANT_ID


class ZentinelleAPIKeyAuthentication(authentication.BaseAuthentication):
    """
    Custom authentication using X-Zentinelle-Key header.

    Usage:
        X-Zentinelle-Key: sk_agent_abc123...
    """

    keyword = 'X-Zentinelle-Key'

    def authenticate(self, request):
        api_key = request.META.get('HTTP_X_ZENTINELLE_KEY', '')

        if not api_key:
            return None  # No API key provided, let other auth methods try

        # Validate key format
        if not api_key.startswith('sk_agent_'):
            raise exceptions.AuthenticationFailed('Invalid API key format')

        # Keys minted before T10 store `sk_agent_` and three random
        # characters, so two live keys can share a prefix (#400): check each
        # one's hash.
        candidates = AgentEndpoint.objects.filter(
            api_key_prefix__in=AgentEndpoint.key_prefixes(api_key),
            status__in=[AgentEndpoint.Status.ACTIVE, AgentEndpoint.Status.PROVISIONING],
        )
        endpoint = next(
            (c for c in candidates if AgentEndpoint.verify_api_key(api_key, c.api_key_hash)), None)
        if endpoint is None:
            raise exceptions.AuthenticationFailed('Invalid API key')

        # Check if endpoint is suspended
        if endpoint.status == AgentEndpoint.Status.SUSPENDED:
            raise exceptions.AuthenticationFailed('Endpoint is suspended')

        if endpoint.api_key_expired():
            raise exceptions.AuthenticationFailed('API key expired')

        from zentinelle.services.hub_identity import verified_hub_identity

        request.verified_hub_identity = verified_hub_identity(endpoint, request)

        # Return (user, auth) tuple - we use endpoint as the "user"
        return (ZentinelleAgentUser(endpoint), api_key)

    def authenticate_header(self, request):
        return self.keyword


class ZentinelleAgentUser:
    """
    Wrapper to make AgentEndpoint work like a Django user for DRF.
    """

    def __init__(self, endpoint: AgentEndpoint):
        self.endpoint = endpoint
        self.tenant_id = endpoint.tenant_id
        self.is_authenticated = True
        self.is_active = endpoint.status == AgentEndpoint.Status.ACTIVE

    @property
    def pk(self):
        return self.endpoint.pk

    @property
    def id(self):
        return self.endpoint.id

    def __str__(self):
        return f"Agent: {self.endpoint.agent_id}"


class ZentinelleServiceUser:
    """
    Principal for a platform-level service key.

    Carries a tenant_id but no AgentEndpoint: the caller is another service
    acting on behalf of a whole tenant, not one agent. Views must still scope
    every query by this tenant_id.
    """

    def __init__(self, api_key_record: APIKey):
        self.api_key = api_key_record
        self.tenant_id = api_key_record.tenant_id
        self.scopes = api_key_record.scopes or []
        self.is_authenticated = True
        self.is_active = api_key_record.is_active

    @property
    def pk(self):
        return self.api_key.pk

    @property
    def id(self):
        return self.api_key.id

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def __str__(self):
        return f"Service: {self.api_key.name}"


class ZentinelleServiceKeyAuthentication(authentication.BaseAuthentication):
    """
    Authenticate a platform-level service key.

    Usage:
        Authorization: Bearer sk_service_...

    Only keys with key_type=SERVICE authenticate here. A user key presented on
    this header is rejected rather than silently upgraded.
    """

    keyword = 'Bearer'

    def authenticate(self, request):
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None

        api_key = header[len('Bearer '):].strip()
        if not api_key.startswith(KeyPrefixes.SERVICE):
            # Not a service key. Let another authenticator handle it.
            return None

        record = _matching_api_key(api_key, key_type=APIKey.KeyType.SERVICE)
        if record is None:
            raise exceptions.AuthenticationFailed('Invalid service key')

        # is_active covers both revocation and expiry.
        if not record.is_active:
            raise exceptions.AuthenticationFailed('Service key is not active')

        if not record.tenant_id:
            raise exceptions.AuthenticationFailed('Service key has no tenant')

        _enforce_api_key_controls(request, record)
        record.record_usage()

        return (ZentinelleServiceUser(record), api_key)

    def authenticate_header(self, request):
        return self.keyword


def _matching_api_key(api_key, **filters):
    """The APIKey whose hash `api_key` matches, or None.

    Every key sharing the prefix is checked: a .get() made two keys with the
    same prefix (possible for keys minted before T10) lock each other out.
    """
    candidates = APIKey.objects.filter(key_prefix__in=APIKey.key_prefixes(api_key), **filters)
    return next((c for c in candidates if APIKey.verify_api_key(api_key, c.key_hash)), None)


def get_endpoint_from_request(request) -> AgentEndpoint:
    """
    Helper to get the authenticated endpoint from a request.
    Raises ValueError if not authenticated via API key.
    """
    if hasattr(request, 'user') and isinstance(request.user, ZentinelleAgentUser):
        return request.user.endpoint
    raise ValueError("Request not authenticated with Zentinelle API key")


def get_tenant_id_from_request(request):
    """
    Helper to get tenant_id from request.
    Works with API key auth (agent), session auth (admin), and open mode.
    """

    # Agent API key auth
    if hasattr(request, 'user') and isinstance(request.user, ZentinelleAgentUser):
        return request.user.tenant_id

    # Service key auth — another Calliope service acting for a tenant
    if hasattr(request, 'user') and isinstance(request.user, ZentinelleServiceUser):
        return request.user.tenant_id

    # Session/portal auth — TenantMembership when present, else standalone default
    user = getattr(request, 'user', None)
    if user and getattr(user, 'is_authenticated', False):
        return resolve_user_tenant_id(user, request=request)

    # Open mode — even anonymous users get the standalone tenant
    if is_open_mode():
        return DEFAULT_STANDALONE_TENANT_ID

    return None


# Backward-compatible alias
get_organization_from_request = get_tenant_id_from_request


class ZentinellePlatformKeyAuthentication(ZentinelleServiceKeyAuthentication):
    """Authenticate platform and service bearer keys for operator APIs."""

    def authenticate(self, request):
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None
        api_key = header[len('Bearer '):].strip()
        if not (api_key.startswith(KeyPrefixes.PLATFORM)
                or api_key.startswith(KeyPrefixes.SERVICE)):
            return None
        record = _matching_api_key(api_key)
        if record is None:
            raise exceptions.AuthenticationFailed('Invalid platform key')
        if not record.is_active:
            raise exceptions.AuthenticationFailed('Platform key is not active')
        if not record.tenant_id:
            raise exceptions.AuthenticationFailed('Platform key has no tenant')
        _enforce_api_key_controls(request, record)
        record.record_usage()
        return (ZentinelleServiceUser(record), api_key)


class ZentinelleCombinedAuthentication(authentication.BaseAuthentication):
    """
    Authentication that accepts agent (sk_agent_) keys.

    In standalone mode, deployment keys are not supported directly.
    """

    keyword = 'X-Zentinelle-Key'

    def authenticate(self, request):
        api_key = request.META.get('HTTP_X_ZENTINELLE_KEY', '')

        if not api_key:
            return None

        # Try agent key
        if api_key.startswith('sk_agent_'):
            return ZentinelleAPIKeyAuthentication().authenticate(request)

        raise exceptions.AuthenticationFailed('Invalid API key format')

    def authenticate_header(self, request):
        return self.keyword


class GatewayAgentAuthentication(authentication.BaseAuthentication):
    """
    Require a registered gateway's credential AND an agent key (#380).

    Usage:
        X-Zentinelle-Gateway-Credential: sk_gateway_...
        X-Zentinelle-Key: sk_agent_...

    The agent key names the tenant. The gateway credential names the gateway,
    and through its registration the tenants that gateway may read provider
    keys for; the view holds one against the other. An agent key alone is
    never enough, because the agent is exactly who the provider key is kept
    from.

    Returns the agent as the user and the GatewayCredential as `auth`. The
    gateway credential is checked first, so a caller without one never learns
    whether an agent key is valid.
    """

    keyword = 'X-Zentinelle-Gateway-Credential'

    def authenticate(self, request):
        credential = GatewayCredential.authenticate(
            request.META.get('HTTP_X_ZENTINELLE_GATEWAY_CREDENTIAL', ''))
        if credential is None:
            raise exceptions.AuthenticationFailed('Invalid gateway credential')

        agent = ZentinelleAPIKeyAuthentication().authenticate(request)
        if agent is None:
            raise exceptions.AuthenticationFailed('X-Zentinelle-Key is required')
        return agent[0], credential

    def authenticate_header(self, request):
        return self.keyword


class AstroliftInstallUser:
    """
    Principal for a connected Astrolift install (#389).

    Carries no tenant_id and no portal role: an install acts on its own
    clusters, within the tenants it was connected for, and views read those
    from `install`.
    """

    def __init__(self, install: AstroliftInstall):
        self.install = install
        self.is_authenticated = True
        self.is_active = install.is_active

    @property
    def pk(self):
        return self.install.pk

    @property
    def id(self):
        return self.install.id

    def __str__(self):
        return f"Astrolift install: {self.install.name}"


class AstroliftInstallAuthentication(authentication.BaseAuthentication):
    """
    Authenticate a connected Astrolift install by its credential (#389).

    Usage:
        Authorization: Bearer sk_astroinst_...

    A bearer token of another kind is refused rather than handed on: these
    endpoints take nothing else.
    """

    keyword = 'Bearer'

    def authenticate(self, request):
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None
        install = AstroliftInstall.authenticate(header[len('Bearer '):].strip())
        if install is None:
            raise exceptions.AuthenticationFailed('Invalid Astrolift install credential')
        AstroliftInstall.objects.filter(pk=install.pk).update(last_used_at=timezone.now())
        return (AstroliftInstallUser(install), install)

    def authenticate_header(self, request):
        return self.keyword


class GatewayUser:
    """Principal for a registered gateway presenting only its own credential."""

    def __init__(self, credential: GatewayCredential):
        self.registration = credential.registration
        self.is_authenticated = True
        self.is_active = True

    @property
    def pk(self):
        return self.registration.pk

    @property
    def id(self):
        return self.registration.id

    def __str__(self):
        return f"Gateway: {self.registration.name}"


class GatewayCredentialAuthentication(authentication.BaseAuthentication):
    """
    Authenticate a registered gateway by its credential alone (#389).

    Usage:
        X-Zentinelle-Gateway-Credential: sk_gateway_...

    For what a gateway reports about itself, such as its cluster's heartbeat.
    Reading a tenant's provider key also takes an agent key; that is
    GatewayAgentAuthentication.
    """

    keyword = 'X-Zentinelle-Gateway-Credential'

    def authenticate(self, request):
        presented = request.META.get('HTTP_X_ZENTINELLE_GATEWAY_CREDENTIAL', '')
        if not presented:
            return None
        credential = GatewayCredential.authenticate(presented)
        if credential is None:
            raise exceptions.AuthenticationFailed('Invalid gateway credential')
        return (GatewayUser(credential), credential)

    def authenticate_header(self, request):
        return self.keyword
