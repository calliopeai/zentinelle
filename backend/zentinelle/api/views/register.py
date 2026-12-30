"""
Agent registration endpoint.
POST /api/zentinelle/v1/register

Authentication:
- Requires a valid bootstrap token in the X-Zentinelle-Bootstrap header
- Bootstrap tokens are issued per-tenant and are used to register new agents
- After registration, agents use their API key for subsequent requests
"""
import hashlib
import hmac
import logging
import uuid

from django.utils.text import slugify
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.serializers import RegisterRequestSerializer
from zentinelle.models import AgentEndpoint, TenantConfig

logger = logging.getLogger(__name__)


class BootstrapTokenPermission(BasePermission):
    """
    Permission class for agent registration supporting three credential flows:

    1. Short-lived single-use ``EnrollmentToken`` (``enrollment_token`` body field
       or ``X-Zentinelle-Enrollment-Token`` header).
    2. Cryptographic workload attestation (``attestation`` body object with
       ``method`` in ``k8s_sa`` | ``spiffe_jwt`` | ``aws_sts``).
    3. Legacy ``BootstrapToken`` DB records or static HMAC bootstrap tokens in
       ``X-Zentinelle-Bootstrap`` (static HMAC can be disabled via
       ``ZENTINELLE_ALLOW_STATIC_BOOTSTRAP=False``).
    """

    message = 'Invalid or missing registration credential.'

    def has_permission(self, request, view):
        # 1. Single-use EnrollmentToken
        enrollment_token = (
            request.META.get('HTTP_X_ZENTINELLE_ENROLLMENT_TOKEN', '')
            or (request.data.get('enrollment_token', '') if isinstance(request.data, dict) else '')
        )
        if enrollment_token:
            from zentinelle.models.enrollment import EnrollmentToken
            agent_type = request.data.get('agent_type') if isinstance(request.data, dict) else None
            tenant_id, _ = EnrollmentToken.consume(str(enrollment_token).strip(), agent_type=agent_type)
            if tenant_id:
                request._zentinelle_tenant_id = tenant_id
                request._zentinelle_auth_method = 'enrollment_token'
                return True
            return False

        # 2. Cryptographic workload attestation (K8s SA JWT, SPIFFE JWT-SVID, AWS STS)
        attestation = request.data.get('attestation') if isinstance(request.data, dict) else None
        if attestation:
            from zentinelle.services.workload_attestation import (
                AttestationError, WorkloadAttestationService)
            tenant_id = request.data.get('tenant_id') if isinstance(request.data, dict) else None
            try:
                result = WorkloadAttestationService().verify(
                    attestation=attestation,
                    tenant_id=tenant_id,
                )
            except AttestationError as exc:
                logger.warning('Workload attestation failed during register: %s', exc)
                return False
            request._zentinelle_tenant_id = result.tenant_id
            request._zentinelle_attestation = result
            request._zentinelle_auth_method = f'attestation:{result.method}'
            return True

        # 3. Legacy BootstrapToken (DB-issued or static HMAC)
        bootstrap_token = request.META.get('HTTP_X_ZENTINELLE_BOOTSTRAP', '')

        if not bootstrap_token or not bootstrap_token.startswith('bt_'):
            return False

        # Try database-issued tokens first
        from zentinelle.models.bootstrap_token import BootstrapToken
        tenant_id, record = BootstrapToken.validate(bootstrap_token)
        if tenant_id:
            request._zentinelle_tenant_id = tenant_id
            request._zentinelle_auth_method = 'bootstrap_token'
            return True
        # A database token that is revoked, expired or used up stays refused;
        # it never gets a second chance as an HMAC token.
        if BootstrapToken.is_issued(bootstrap_token):
            return False

        # Fall back to HMAC validation unless explicitly disabled
        return self._validate_hmac(request, bootstrap_token)

    @staticmethod
    def _validate_hmac(request, bootstrap_token):
        import os

        from django.conf import settings

        allow_static = getattr(settings, 'ZENTINELLE_ALLOW_STATIC_BOOTSTRAP', None)
        if allow_static is None:
            env_val = os.environ.get('ZENTINELLE_ALLOW_STATIC_BOOTSTRAP', 'true').strip().lower()
            allow_static = env_val not in ('0', 'false', 'no')
        if not allow_static:
            logger.warning('Static HMAC bootstrap registration is disabled (ZENTINELLE_ALLOW_STATIC_BOOTSTRAP=False)')
            return False

        try:
            parts = bootstrap_token.split('_', 2)
            if len(parts) != 3:
                return False

            _, tenant_id, provided_sig = parts
            if not tenant_id:
                return False

            secret = os.environ.get('ZENTINELLE_BOOTSTRAP_SECRET', '')
            if not secret:
                logger.warning(
                    'ZENTINELLE_BOOTSTRAP_SECRET not set; bootstrap registration disabled'
                )
                return False

            from config.secret_guard import PLACEHOLDERS
            if not getattr(settings, 'DEBUG', False) and secret.strip().lower() in PLACEHOLDERS:
                logger.warning(
                    'Refusing dev placeholder ZENTINELLE_BOOTSTRAP_SECRET in production'
                )
                return False

            expected_sig = hmac.new(
                secret.encode(),
                tenant_id.encode(),
                hashlib.sha256,
            ).hexdigest()

            if not hmac.compare_digest(expected_sig, provided_sig):
                logger.warning(f'Bootstrap token signature mismatch for tenant: {tenant_id}')
                return False

            request._zentinelle_tenant_id = tenant_id
            request._zentinelle_auth_method = 'bootstrap_hmac'
            return True

        except (ValueError, IndexError):
            return False


class RegisterView(APIView):
    """
    Register a new agent endpoint.

    This is called by agents on startup to register themselves.
    Returns an API key that must be used for subsequent requests.
    """

    permission_classes = [BootstrapTokenPermission]

    def post(self, request):
        serializer = RegisterRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Get tenant_id from the authenticated bootstrap token
        tenant_id = getattr(request, '_zentinelle_tenant_id', None)
        if not tenant_id:
            return Response(
                {'error': 'Invalid bootstrap token'},
                status=status.HTTP_403_FORBIDDEN
            )

        from zentinelle.services.agent_taxonomy import (inherit_taxonomy,
                                                        validate_taxonomy)
        metadata = dict(data.get('metadata') or {})
        tenant_config = TenantConfig.objects.filter(tenant_id=tenant_id).first()
        extensions = (tenant_config.settings or {}).get('taxonomy_extensions', []) if tenant_config else []
        taxonomy = validate_taxonomy(metadata.get('taxonomy', []), tenant_extensions=extensions)
        parent_id = metadata.get('parent_agent_id')
        if parent_id:
            parent = AgentEndpoint.objects.filter(tenant_id=tenant_id, agent_id=str(parent_id)).first()
            if parent is None:
                return Response({'error': 'parent_agent_id is not registered in this tenant'}, status=400)
            try:
                taxonomy = inherit_taxonomy(parent.metadata.get('taxonomy', {}), taxonomy)
            except ValueError as exc:
                return Response({'error': str(exc)}, status=400)
        metadata['taxonomy'] = taxonomy
        auth_method = getattr(request, '_zentinelle_auth_method', None)
        if auth_method:
            metadata['registration_auth_method'] = auth_method
        attestation_result = getattr(request, '_zentinelle_attestation', None)
        if attestation_result is not None:
            metadata['workload_identity'] = attestation_result.workload_id

        # Generate agent_id if not provided
        agent_id = data.get('agent_id')
        if not agent_id:
            agent_type = data['agent_type']
            suffix = uuid.uuid4().hex[:8]
            agent_id = slugify(f"{agent_type}-{suffix}")

        # agent_id is unique per tenant, not globally: the model constrains
        # ('tenant_id', 'agent_id'). Looking it up unscoped let one tenant's
        # slug block another's, and the 409 disclosed that the slug was taken
        # in an account the caller cannot see.
        existing = AgentEndpoint.objects.filter(
            tenant_id=tenant_id, agent_id=agent_id
        ).first()
        if existing is not None:
            refusal = self._refuse_reregister(existing, data['agent_type'])
            if refusal is not None:
                return refusal

        # Generate API key. Registration is the only time the plaintext exists,
        # so a re-register has to mint a fresh one for the caller to use.
        api_key, key_hash, key_prefix = AgentEndpoint.generate_api_key()

        if existing is not None:
            # Idempotent re-register. Astrolift sets agent_id to the deployment
            # slug, and a redeploy reuses that slug, so this has to update the
            # existing identity rather than fail. Config is left alone: it may
            # have been tuned since the first registration.
            existing.name = data.get('name', existing.name)
            existing.api_key_hash = key_hash
            existing.api_key_prefix = key_prefix
            existing.capabilities = data.get('capabilities', existing.capabilities)
            preserved_containment = (existing.metadata or {}).get('containment')
            merged_metadata = dict(metadata or {})
            if preserved_containment is not None and 'containment' not in merged_metadata:
                merged_metadata['containment'] = preserved_containment
            existing.metadata = merged_metadata
            existing.health = AgentEndpoint.Health.UNKNOWN
            # Named fields only: a full save would write back the status read
            # before the key was minted, and so undo a suspend that landed
            # in between.
            existing.save(update_fields=['name', 'api_key_hash', 'api_key_prefix', 'capabilities',
                                         'metadata', 'health', 'updated_at'])

            endpoint = existing
            created = False
            logger.info(f"Re-registered agent: {agent_id} for tenant {tenant_id}")
        else:
            endpoint = AgentEndpoint.objects.create(
                tenant_id=tenant_id,
                agent_id=agent_id,
                name=data.get('name', agent_id),
                agent_type=data['agent_type'],
                api_key_hash=key_hash,
                api_key_prefix=key_prefix,
                capabilities=data.get('capabilities', []),
                metadata=metadata,
                status=AgentEndpoint.Status.ACTIVE,
                health=AgentEndpoint.Health.UNKNOWN,
                config=self._get_default_config(),
                bootstrap_registered=True,
            )
            created = True
            logger.info(f"Registered new agent: {agent_id} for tenant {tenant_id}")

        # Get effective policies for this endpoint
        from zentinelle.services.policy_engine import PolicyEngine
        engine = PolicyEngine()
        policies = engine.get_effective_policies(endpoint)

        response_data = {
            'agent_id': endpoint.agent_id,
            'api_key': api_key,  # Only time this is returned!
            'config': endpoint.config,
            'policies': [
                {
                    'id': str(p.id),
                    'name': p.name,
                    'type': p.policy_type,
                    'enforcement': p.enforcement,
                    'action': p.action,
                    'block_level': p.block_level,
                    'steer_message': p.steer_message,
                    'escalation': p.escalation,
                    'config': p.config,
                }
                for p in policies
            ],
        }

        return Response(
            response_data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @staticmethod
    def _refuse_reregister(existing, agent_type):
        """Why a bootstrap token may not re-register `existing`, or None.

        A bootstrap token is a tenant-wide registration credential, so a
        re-register may only restart an agent this same path made and that is
        still running as the same kind of agent. Anything else would let the
        token's holder take the agent over: revive one that was stopped, lift
        an agent into a more trusted type, or replace the key of an agent whose
        key the portal, an operator or Astrolift issued.
        """
        if (not existing.bootstrap_registered or existing.astrolift_install_id is not None
                or existing.api_key_expires_at is not None):
            return Response(
                {'error': 'agent_id_taken',
                 'detail': f'Agent {existing.agent_id} was not registered with a bootstrap token, '
                           'or its key is managed, so a bootstrap token cannot re-register it.'},
                status=status.HTTP_409_CONFLICT,
            )
        if existing.status != AgentEndpoint.Status.ACTIVE:
            return Response(
                {'error': 'agent_stopped',
                 'detail': f'Agent {existing.agent_id} was stopped ({existing.status}) and stays stopped.'},
                status=status.HTTP_409_CONFLICT,
            )
        if existing.agent_type != agent_type:
            return Response(
                {'error': 'agent_type_mismatch',
                 'detail': f'Agent {existing.agent_id} is registered as {existing.agent_type}; '
                           'a re-register cannot change its type.'},
                status=status.HTTP_409_CONFLICT,
            )
        return None

    def _get_default_config(self) -> dict:
        """Default configuration for new agents."""
        return {
            'heartbeat_interval_seconds': 60,
            'event_batch_size': 100,
            'event_flush_interval_seconds': 5,
            'config_refresh_interval_seconds': 300,
        }
