"""Retained Session Evidence API endpoints (#500).

GET /api/zentinelle/v1/sessions?window_days=30&limit=50
GET /api/zentinelle/v1/sessions/<session_id>/evidence?download=1
"""
import re

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.session_evidence import (get_tenant_session_evidence,
                                                  list_tenant_sessions)

_MIN_WINDOW_DAYS = 1
_MAX_WINDOW_DAYS = 365
_MIN_LIMIT = 1
_MAX_LIMIT = 200
_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


class _SessionEvidenceReadAccess(PortalAccess):
    """Allow portal users (including viewers) and service keys to read session evidence."""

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


def _safe_filename_id(session_id: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub('_', session_id).strip('._-')
    return (cleaned or 'session')[:80]


class SessionListView(APIView):
    """GET /api/zentinelle/v1/sessions?window_days=30&limit=50"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_SessionEvidenceReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)

        try:
            raw_window = int(request.query_params.get('window_days', 30))
        except (TypeError, ValueError):
            return Response({'error': 'window_days must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        window_days = max(_MIN_WINDOW_DAYS, min(_MAX_WINDOW_DAYS, raw_window))

        try:
            raw_limit = int(request.query_params.get('limit', 50))
        except (TypeError, ValueError):
            return Response({'error': 'limit must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        limit = max(_MIN_LIMIT, min(_MAX_LIMIT, raw_limit))

        sessions = list_tenant_sessions(tenant_id, window_days=window_days, limit=limit)
        return Response({
            'sessions': sessions,
            'window_days': window_days,
            'limit': limit,
        })


class SessionEvidenceView(APIView):
    """GET /api/zentinelle/v1/sessions/<str:session_id>/evidence?download=1"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_SessionEvidenceReadAccess]

    def get(self, request, session_id: str):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)

        evidence = get_tenant_session_evidence(tenant_id, session_id)
        if evidence is None:
            return Response(
                {'error': f'Session "{session_id}" not found'},
                status=status.HTTP_404_NOT_FOUND,
            )

        response = Response(evidence)
        download = (request.query_params.get('download') or '').strip().lower()
        if download in ('1', 'true'):
            safe_id = _safe_filename_id(session_id)
            response['Content-Disposition'] = (
                f'attachment; filename="zentinelle-session-{safe_id}.evidence.json"'
            )
        return response
