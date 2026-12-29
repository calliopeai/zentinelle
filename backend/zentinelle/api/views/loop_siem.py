"""Runaway loop detection & SIEM (CEF / NDJSON) export endpoints (#591).

POST /api/zentinelle/v1/observability/loop-check
GET  /api/zentinelle/v1/observability/export/siem?format=ndjson|cef&window_hours=24&limit=1000
"""
from django.http import HttpResponse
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
from zentinelle.services.loop_detector import (detect_runaway_loop,
                                               export_siem_events)

_MIN_WINDOW_HOURS = 1
_MAX_WINDOW_HOURS = 720
_MIN_LIMIT = 1
_MAX_LIMIT = 5000


class _LoopCheckAccess(BasePermission):
    """Allow agents, gateways/service keys, and portal users to run loop checks."""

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


class _SiemReadAccess(PortalAccess):
    """Allow portal roles (including viewers) and service keys to read SIEM exports."""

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


def _parse_positive_int(data, key, default):
    if key not in data or data[key] is None:
        return default, None
    val = data[key]
    if isinstance(val, bool):
        return None, f'{key} must be a positive integer'
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        return None, f'{key} must be a positive integer'
    if parsed < 1:
        return None, f'{key} must be >= 1'
    return parsed, None


class LoopCheckView(APIView):
    """POST /api/zentinelle/v1/observability/loop-check"""

    authentication_classes = [
        *PORTAL_AUTH,
        ZentinelleServiceKeyAuthentication,
        ZentinelleAPIKeyAuthentication,
    ]
    permission_classes = [_LoopCheckAccess]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        tool_calls = data.get('tool_calls')
        if not isinstance(tool_calls, list):
            return Response(
                {'error': 'tool_calls must be a list of tool call objects'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if any(not isinstance(item, dict) for item in tool_calls):
            return Response(
                {'error': 'Each entry in tool_calls must be a JSON object'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        kwargs = {}
        defaults = (
            ('max_repeats', 4),
            ('max_error_streak', 3),
            ('max_ping_pong_cycles', 3),
            ('max_calls_per_minute', 30),
        )
        for key, default in defaults:
            val, err = _parse_positive_int(data, key, default)
            if err:
                return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
            kwargs[key] = val

        result = detect_runaway_loop(tool_calls, **kwargs)
        return Response(result, status=status.HTTP_200_OK)


class SiemExportView(APIView):
    """GET /api/zentinelle/v1/observability/export/siem?format=ndjson|cef&window_hours=24&limit=1000"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_SiemReadAccess]

    # Bypass DRF ?format= content negotiation so ?format=cef and ?format=ndjson do not 404.
    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer
        return (JSONRenderer(), JSONRenderer.media_type)

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        fmt = (request.query_params.get('format') or 'ndjson').strip().lower()
        if fmt not in ('ndjson', 'cef'):
            return Response(
                {'error': f"Unsupported format {fmt!r}. Choose 'ndjson' or 'cef'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            window_hours = int(request.query_params.get('window_hours', 24))
        except (TypeError, ValueError):
            return Response(
                {'error': 'window_hours must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        window_hours = max(_MIN_WINDOW_HOURS, min(_MAX_WINDOW_HOURS, window_hours))

        try:
            limit = int(request.query_params.get('limit', 1000))
        except (TypeError, ValueError):
            return Response(
                {'error': 'limit must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limit = max(_MIN_LIMIT, min(_MAX_LIMIT, limit))

        body, count = export_siem_events(
            str(tenant_id),
            fmt=fmt,
            window_hours=window_hours,
            limit=limit,
        )

        content_type = (
            'text/plain; charset=utf-8'
            if fmt == 'cef'
            else 'application/x-ndjson; charset=utf-8'
        )
        response = HttpResponse(body, content_type=content_type)
        response['X-Zentinelle-Export-Count'] = str(count)
        return response
