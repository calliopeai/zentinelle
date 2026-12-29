"""Security testing endpoints: indirect injection scanning (#582) & red-team suite (#592).

POST /api/zentinelle/v1/security/scan-indirect
POST /api/zentinelle/v1/security/red-team
"""
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import (ZentinelleAgentUser,
                                 ZentinelleAPIKeyAuthentication,
                                 ZentinelleServiceKeyAuthentication,
                                 ZentinelleServiceUser)
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.indirect_injection import scan_indirect_injection
from zentinelle.services.red_team import run_tenant_red_team


class _IndirectScanAccess(BasePermission):
    """Allow agents, gateways/service keys, and portal users to scan untrusted text."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if isinstance(user, (ZentinelleServiceUser, ZentinelleAgentUser)):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_view
        return can_view(user)


class _RedTeamReadAccess(PortalAccess):
    """Allow portal roles (including viewers) and service keys to run read-only red-team simulations."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if isinstance(user, ZentinelleServiceUser):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_view
        return can_view(user)


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


class IndirectInjectionScanView(APIView):
    """POST /api/zentinelle/v1/security/scan-indirect"""

    authentication_classes = [
        *PORTAL_AUTH,
        ZentinelleServiceKeyAuthentication,
        ZentinelleAPIKeyAuthentication,
    ]
    permission_classes = [_IndirectScanAccess]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        text = data.get('text')
        if not isinstance(text, str):
            return Response(
                {'error': '"text" is required and must be a string.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        source = data.get('source', 'tool_output')
        if source is None:
            source = 'tool_output'
        if not isinstance(source, str) or not source.strip():
            return Response(
                {'error': '"source" must be a non-empty string.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = scan_indirect_injection(text, source=source.strip())
        return Response(result, status=status.HTTP_200_OK)


class RedTeamRunView(APIView):
    """POST /api/zentinelle/v1/security/red-team"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_RedTeamReadAccess]

    def post(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data if isinstance(request.data, dict) else {}
        probe_ids = data.get('probe_ids')
        try:
            report = run_tenant_red_team(str(tenant_id), probe_ids=probe_ids)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(report, status=status.HTTP_200_OK)
