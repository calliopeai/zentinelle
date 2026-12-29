"""WORM Audit Checkpoint & GDPR DSAR Subject Export API (#588).

GET /api/zentinelle/v1/compliance/worm-checkpoint?window_days=30
GET /api/zentinelle/v1/compliance/dsar?user_id=...&download=1
"""
import json
import re

from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.audit_integrity import (
    export_gdpr_dsar_bundle, generate_tenant_worm_checkpoint)


class _ComplianceReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read checkpoints."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        from zentinelle.api.auth import ZentinelleServiceUser
        if isinstance(user, ZentinelleServiceUser):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_view
        return can_view(user)


class _ComplianceOperatorAccess(PortalAccess):
    """Allow only operators/admins and service keys to export GDPR DSAR bundles."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        from zentinelle.api.auth import ZentinelleServiceUser
        if isinstance(user, ZentinelleServiceUser):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_mutate
        return can_mutate(user)


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


def _sanitize_filename_segment(value: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '_', value).strip('._')
    return (cleaned or 'subject')[:64]


class WormCheckpointView(APIView):
    """GET /api/zentinelle/v1/compliance/worm-checkpoint?window_days=30"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_ComplianceReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_days = request.GET.get('window_days', '30')
        try:
            window_days = int(raw_days)
        except (TypeError, ValueError):
            return Response(
                {'error': 'window_days must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        window_days = max(1, min(window_days, 365))
        checkpoint = generate_tenant_worm_checkpoint(
            str(tenant_id),
            window_days=window_days,
        )
        return Response(checkpoint, status=status.HTTP_200_OK)


class GdprDsarExportView(APIView):
    """GET /api/zentinelle/v1/compliance/dsar?user_id=...&download=1"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_ComplianceOperatorAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        user_id = (request.GET.get('user_id') or '').strip()
        if not user_id:
            return Response(
                {'error': 'user_id query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        bundle = export_gdpr_dsar_bundle(str(tenant_id), user_id)

        download_flag = (request.GET.get('download') or '').strip().lower()
        if download_flag in ('1', 'true'):
            safe_user = _sanitize_filename_segment(user_id)
            body = json.dumps(bundle, indent=2, sort_keys=True)
            response = HttpResponse(
                body,
                content_type='application/json; charset=utf-8',
            )
            response['Content-Disposition'] = (
                f'attachment; filename="zentinelle-dsar-{safe_user}.json"'
            )
            return response

        return Response(bundle, status=status.HTTP_200_OK)
