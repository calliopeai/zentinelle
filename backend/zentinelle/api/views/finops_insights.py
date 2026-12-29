"""FinOps Burn-Rate Insights & Commercial Ingest-Volume Metering API views (#584, #593).

- GET /api/zentinelle/v1/finops/insights?window_days=30
- GET /api/zentinelle/v1/finops/metering?window_days=30
"""
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.finops_insights import (DEFAULT_WINDOW_DAYS,
                                                 clamp_window_days,
                                                 get_tenant_finops_insights,
                                                 get_tenant_ingest_metering)


class _FinOpsReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read FinOps insights."""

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


def _parse_window_days(request) -> tuple[int | None, Response | None]:
    raw = request.query_params.get('window_days')
    if raw is None or raw == '':
        return DEFAULT_WINDOW_DAYS, None
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        return None, Response(
            {'error': 'window_days must be an integer'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return clamp_window_days(parsed), None


class FinOpsInsightsView(APIView):
    """GET /api/zentinelle/v1/finops/insights?window_days=30"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_FinOpsReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        window_days, err = _parse_window_days(request)
        if err is not None:
            return err

        payload = get_tenant_finops_insights(str(tenant_id), window_days=window_days)
        return Response(payload)


class IngestMeteringView(APIView):
    """GET /api/zentinelle/v1/finops/metering?window_days=30"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_FinOpsReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        window_days, err = _parse_window_days(request)
        if err is not None:
            return err

        payload = get_tenant_ingest_metering(str(tenant_id), window_days=window_days)
        return Response(payload)
