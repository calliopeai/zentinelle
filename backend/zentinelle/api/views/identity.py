"""
Enterprise identity REST endpoints:
- Multi-tenant portal listing & switching (/identity/tenants, /identity/tenants/switch)
- SAML 2.0 SP Metadata, Login initiation, and ACS (/identity/saml/<tenant_id>/...)
- TOTP MFA enrollment, verification, and disable (/identity/mfa/...)
- Short-lived single-use EnrollmentToken minting (/identity/enrollment-tokens)
- Cryptographic workload attestation (/identity/attest)
"""
import logging

from django.contrib.auth import login
from django.http import HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import get_tenant_id_from_request
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mfa import (build_provisioning_uri,
                                 generate_recovery_codes, generate_totp_secret,
                                 verify_and_consume_recovery_code, verify_totp)
from zentinelle.auth.roles import can_admin, can_mutate, get_role
from zentinelle.auth.saml import (SAMLValidationError, build_authn_request,
                                  build_sp_metadata, provision_saml_user,
                                  validate_saml_response)
from zentinelle.models.enrollment import EnrollmentToken
from zentinelle.models.identity import (TenantIdentityProvider,
                                        TenantMembership, UserMFADevice)
from zentinelle.services.workload_attestation import (
    AttestationError, WorkloadAttestationService)

logger = logging.getLogger(__name__)


class IdentityTenantsView(APIView):
    """List active tenant memberships for the authenticated portal user."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def get(self, request):
        memberships = TenantMembership.objects.filter(
            user_id=str(request.user.pk),
            is_active=True,
        ).order_by('-is_default', 'created_at')
        active_tenant_id = get_tenant_id_from_request(request)
        return Response({
            'active_tenant_id': active_tenant_id,
            'tenants': [
                {
                    'tenant_id': m.tenant_id,
                    'role': m.role,
                    'scoped_teams': m.scoped_teams,
                    'scoped_projects': m.scoped_projects,
                    'is_default': m.is_default,
                }
                for m in memberships
            ],
        })


class IdentityTenantSwitchView(APIView):
    """Switch the portal session's active tenant after verifying active membership."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tenant_id = str(request.data.get('tenant_id', '')).strip()
        if not tenant_id:
            return Response(
                {'error': 'tenant_id is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        membership = TenantMembership.objects.filter(
            user_id=str(request.user.pk),
            tenant_id=tenant_id,
            is_active=True,
        ).first()
        if membership is None:
            return Response(
                {'error': 'You are not an active member of this tenant'},
                status=status.HTTP_403_FORBIDDEN,
            )

        request.session['active_tenant_id'] = membership.tenant_id
        return Response({
            'active_tenant_id': membership.tenant_id,
            'role': membership.role,
        })


class SAMLMetadataView(APIView):
    """Serve SAML 2.0 Service Provider metadata XML for a tenant."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, tenant_id):
        acs_url = request.build_absolute_uri(
            f'/api/zentinelle/v1/identity/saml/{tenant_id}/acs'
        )
        metadata_url = request.build_absolute_uri(
            f'/api/zentinelle/v1/identity/saml/{tenant_id}/metadata'
        )
        xml = build_sp_metadata(tenant_id=tenant_id, acs_url=acs_url, entity_id=metadata_url)
        return HttpResponse(xml, content_type='application/samlmetadata+xml')


class SAMLLoginView(APIView):
    """Initiate SAML 2.0 SP-initiated SSO login for a tenant."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, tenant_id):
        idp = TenantIdentityProvider.objects.filter(
            tenant_id=tenant_id,
            protocol=TenantIdentityProvider.Protocol.SAML,
            enabled=True,
        ).first()
        if idp is None:
            return Response({'error': 'SAML IdP not configured for tenant'}, status=status.HTTP_404_NOT_FOUND)

        acs_url = request.build_absolute_uri(
            f'/api/zentinelle/v1/identity/saml/{tenant_id}/acs'
        )
        metadata_url = request.build_absolute_uri(
            f'/api/zentinelle/v1/identity/saml/{tenant_id}/metadata'
        )
        relay_state = request.GET.get('next', '')
        try:
            redirect_url, req_id = build_authn_request(
                idp=idp,
                acs_url=acs_url,
                entity_id=metadata_url,
                relay_state=relay_state,
            )
        except SAMLValidationError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        request.session['saml_request_id'] = req_id
        request.session['saml_tenant_id'] = tenant_id
        return redirect(redirect_url)


class SAMLACSView(APIView):
    """SAML 2.0 Assertion Consumer Service (ACS) endpoint."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, tenant_id):
        idp = TenantIdentityProvider.objects.filter(
            tenant_id=tenant_id,
            protocol=TenantIdentityProvider.Protocol.SAML,
            enabled=True,
        ).first()
        if idp is None:
            return Response({'error': 'SAML IdP not configured for tenant'}, status=status.HTTP_404_NOT_FOUND)

        saml_response = request.data.get('SAMLResponse') or request.POST.get('SAMLResponse', '')
        expected_audience = request.build_absolute_uri(
            f'/api/zentinelle/v1/identity/saml/{tenant_id}/metadata'
        )
        expected_in_response_to = request.session.pop('saml_request_id', None)
        request.session.pop('saml_tenant_id', None)

        try:
            assertion_data = validate_saml_response(
                saml_response_b64=saml_response,
                idp=idp,
                expected_audience=expected_audience,
                expected_in_response_to=expected_in_response_to,
            )
        except SAMLValidationError as exc:
            logger.warning('SAML ACS validation failed for tenant %s: %s', tenant_id, exc)
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user, role = provision_saml_user(assertion_data, idp)
        if not user.is_active:
            return Response({'error': 'Account is disabled'}, status=status.HTTP_403_FORBIDDEN)

        login(request, user)
        request.session['active_tenant_id'] = tenant_id

        relay_state = str(request.data.get('RelayState') or request.POST.get('RelayState', '')).strip()
        if relay_state.startswith('/') and not relay_state.startswith('//'):
            return redirect(relay_state)

        return Response({
            'authenticated': True,
            'tenant_id': tenant_id,
            'username': user.username,
            'email': user.email,
            'role': role,
        })


class MFAEnrollView(APIView):
    """Enroll a new TOTP MFA device for the authenticated portal user."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def post(self, request):
        name = str(request.data.get('name', 'Authenticator App')).strip() or 'Authenticator App'
        secret = generate_totp_secret()
        plaintext_codes, hashed_codes = generate_recovery_codes()

        device = UserMFADevice.objects.create(
            user_id=str(request.user.pk),
            name=name,
            secret=secret,
            is_active=False,
            recovery_code_hashes=hashed_codes,
        )
        uri = build_provisioning_uri(secret=secret, username=request.user.username)
        return Response(
            {
                'device_id': str(device.id),
                'name': device.name,
                'secret': secret,
                'provisioning_uri': uri,
                'recovery_codes': plaintext_codes,
                'active': False,
            },
            status=status.HTTP_201_CREATED,
        )


class MFAVerifyView(APIView):
    """Verify a TOTP code or recovery code, activating a pending device if needed."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def post(self, request):
        device_id = request.data.get('device_id')
        code = str(request.data.get('code', '')).strip()
        recovery_code = str(request.data.get('recovery_code', '')).strip()

        qs = UserMFADevice.objects.filter(user_id=str(request.user.pk))
        if device_id:
            device = qs.filter(id=device_id).first()
        else:
            device = qs.order_by('-is_active', '-created_at').first()

        if device is None:
            return Response({'error': 'No MFA device found'}, status=status.HTTP_404_NOT_FOUND)

        if recovery_code:
            if not device.is_active:
                return Response({'error': 'MFA device is not active'}, status=status.HTTP_400_BAD_REQUEST)
            if not verify_and_consume_recovery_code(device, recovery_code):
                return Response({'error': 'Invalid recovery code'}, status=status.HTTP_400_BAD_REQUEST)
            request.session['mfa_verified'] = True
            return Response({
                'verified': True,
                'active': True,
                'method': 'recovery_code',
                'remaining_recovery_codes': len(device.recovery_code_hashes or []),
            })

        ok, matched_step = verify_totp(
            secret=device.secret,
            code=code,
            last_used_step=device.last_used_step,
        )
        if not ok:
            return Response({'error': 'Invalid or replayed TOTP code'}, status=status.HTTP_400_BAD_REQUEST)

        device.is_active = True
        device.last_used_step = matched_step
        device.last_used_at = timezone.now()
        device.save(update_fields=['is_active', 'last_used_step', 'last_used_at', 'updated_at'])
        request.session['mfa_verified'] = True

        return Response({
            'verified': True,
            'active': True,
            'method': 'totp',
            'device_id': str(device.id),
        })


class MFADisableView(APIView):
    """Disable TOTP MFA for the authenticated user after verifying a TOTP or recovery code."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def post(self, request):
        device = UserMFADevice.objects.filter(user_id=str(request.user.pk), is_active=True).first()
        if device is None:
            return Response({'error': 'No active MFA device'}, status=status.HTTP_404_NOT_FOUND)

        code = str(request.data.get('code', '')).strip()
        recovery_code = str(request.data.get('recovery_code', '')).strip()

        verified = False
        if recovery_code:
            verified = verify_and_consume_recovery_code(device, recovery_code)
        elif code:
            ok, _ = verify_totp(device.secret, code, last_used_step=device.last_used_step)
            verified = ok

        if not verified:
            return Response(
                {'error': 'Valid TOTP code or recovery code is required to disable MFA'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        UserMFADevice.objects.filter(user_id=str(request.user.pk)).delete()
        request.session.pop('mfa_verified', None)
        return Response({'disabled': True})


class EnrollmentTokenCreateView(APIView):
    """Mint a short-lived, single-use enrollment token for the active tenant."""

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated, PortalAccess]

    def post(self, request):
        if not (can_admin(request.user) or can_mutate(request.user)):
            return Response({'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        tenant_id = get_tenant_id_from_request(request)
        if not tenant_id:
            return Response({'error': 'No active tenant'}, status=status.HTTP_400_BAD_REQUEST)

        ttl_minutes = int(request.data.get('ttl_minutes', 15))
        max_uses = int(request.data.get('max_uses', 1))
        allowed_agent_types = request.data.get('allowed_agent_types') or []
        label = str(request.data.get('label', '')).strip()

        raw_token, record = EnrollmentToken.generate(
            tenant_id=tenant_id,
            ttl_minutes=ttl_minutes,
            allowed_agent_types=allowed_agent_types,
            max_uses=max_uses,
            label=label,
            created_by=getattr(request.user, 'username', ''),
        )
        return Response(
            {
                'id': str(record.id),
                'tenant_id': record.tenant_id,
                'token': raw_token,
                'token_prefix': record.token_prefix,
                'max_uses': record.max_uses,
                'allowed_agent_types': record.allowed_agent_types,
                'expires_at': record.expires_at.isoformat(),
                'role': get_role(request.user, tenant_id=tenant_id),
            },
            status=status.HTTP_201_CREATED,
        )


class WorkloadAttestView(APIView):
    """Verify cryptographic workload attestation (k8s_sa, spiffe_jwt, aws_sts)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        attestation = request.data.get('attestation') or request.data
        tenant_id = request.data.get('tenant_id') or attestation.get('tenant_id')
        service = WorkloadAttestationService()
        try:
            result = service.verify(attestation=attestation, tenant_id=tenant_id)
        except AttestationError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)

        return Response({
            'attested': True,
            'method': result.method,
            'tenant_id': result.tenant_id,
            'workload_id': result.workload_id,
        })
