"""FinOps FOCUS 1.1 export API endpoint (#572, #584).

GET /api/zentinelle/v1/finops/focus?format=csv|json&window_days=30
"""
from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.focus_export import (FOCUS_1_1_COLUMNS,
                                              export_focus_rows,
                                              render_focus_csv)

_MAX_WINDOW_DAYS = 365


class _FocusReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read FOCUS exports."""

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


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


class FocusExportView(APIView):
    """GET /api/zentinelle/v1/finops/focus?format=csv|json&window_days=30"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_FocusReadAccess]

    # Bypass DRF ?format= content negotiation so ?format=csv does not 404.
    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer
        return (JSONRenderer(), JSONRenderer.media_type)

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)

        try:
            window_days = int(request.query_params.get('window_days', 30))
        except (TypeError, ValueError):
            return Response(
                {'error': 'window_days must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if window_days < 1 or window_days > _MAX_WINDOW_DAYS:
            return Response(
                {'error': f'window_days must be between 1 and {_MAX_WINDOW_DAYS}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        fmt = (request.query_params.get('format') or 'json').strip().lower()
        if fmt not in ('json', 'csv'):
            return Response(
                {'error': f"Unsupported format {fmt!r}. Choose 'json' or 'csv'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = export_focus_rows(str(tenant_id), window_days=window_days)

        if fmt == 'csv':
            csv_body = render_focus_csv(rows)
            response = HttpResponse(csv_body, content_type='text/csv; charset=utf-8')
            response['Content-Disposition'] = 'attachment; filename="focus_1_1_export.csv"'
            return response

        return Response({
            'spec': 'FOCUS 1.1',
            'window_days': window_days,
            'count': len(rows),
            'columns': list(FOCUS_1_1_COLUMNS),
            'rows': rows,
        })
