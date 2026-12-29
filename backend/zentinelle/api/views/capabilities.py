"""Edition and runtime capability discovery endpoint (Spec 45 D5).

GET /api/zentinelle/v1/capabilities
"""
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.extensions import get_edition_info


class _CapabilitiesReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read capabilities."""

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


class CapabilitiesView(APIView):
    """GET /api/zentinelle/v1/capabilities"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_CapabilitiesReadAccess]

    def get(self, request):
        return Response(get_edition_info(), status=status.HTTP_200_OK)
