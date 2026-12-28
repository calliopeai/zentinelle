"""Live AI Bill of Materials (AI-BOM) CycloneDX 1.6 Export API endpoint.

GET /api/zentinelle/v1/compliance/ai-bom?window_days=30&download=1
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
from zentinelle.services.ai_bom import (DEFAULT_WINDOW_DAYS,
                                        build_cyclonedx_ai_bom,
                                        clamp_window_days)

CYCLONEDX_CONTENT_TYPE = 'application/vnd.cyclonedx+json'


class _AIBomReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read AI-BOM."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        return bool(request.user and request.user.is_authenticated)


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_.-]+', '-', str(value)).strip('-')
    return cleaned or 'tenant'


class AIBomView(APIView):
    """GET /api/zentinelle/v1/compliance/ai-bom"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_AIBomReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_window = request.query_params.get('window_days')
        if raw_window is None or raw_window == '':
            window_days = DEFAULT_WINDOW_DAYS
        else:
            try:
                window_days = clamp_window_days(int(raw_window))
            except (TypeError, ValueError):
                return Response(
                    {'error': 'window_days must be an integer'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        bom = build_cyclonedx_ai_bom(tenant_id, window_days=window_days)

        download_flag = str(request.query_params.get('download', '')).strip().lower()
        if download_flag in ('1', 'true'):
            filename = f'zentinelle-ai-bom-{_safe_filename_part(tenant_id)}.cdx.json'
            response = HttpResponse(
                json.dumps(bom, indent=2),
                content_type=CYCLONEDX_CONTENT_TYPE,
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        return Response(bom, status=status.HTTP_200_OK)
