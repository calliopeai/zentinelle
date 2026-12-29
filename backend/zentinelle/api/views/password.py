"""
Operator password change endpoint for the GRC portal.

POST /api/zentinelle/v1/auth/change-password
"""
import logging

from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.permissions import PORTAL_AUTH
from zentinelle.models import AuditLog
from zentinelle.schema.auth_helpers import get_request_tenant_id

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 12
MUST_CHANGE_PASSWORD_CACHE_PREFIX = 'zentinelle:must_change_password:'


def must_change_password_cache_key(user_id) -> str:
    """Return the cache key tracking whether a user must change their password."""
    return f'{MUST_CHANGE_PASSWORD_CACHE_PREFIX}{user_id}'


def _clear_must_change_password(request, user) -> None:
    """Clear any must_change_password flag stored in cache, session, or profile."""
    try:
        cache.delete(must_change_password_cache_key(user.pk))
    except Exception:
        logger.debug('Could not clear must_change_password cache key for user %s', user.pk)

    session = getattr(request, 'session', None)
    if session is not None and 'must_change_password' in session:
        session['must_change_password'] = False

    profile = getattr(user, 'profile', None)
    if profile is not None and hasattr(profile, 'must_change_password'):
        if profile.must_change_password:
            profile.must_change_password = False
            if hasattr(profile, 'save'):
                profile.save(update_fields=['must_change_password'])


class ChangePasswordView(APIView):
    """
    Change the authenticated operator's password.

    POST /api/zentinelle/v1/auth/change-password
    Body: {"current_password": "...", "new_password": "..."}
    """

    authentication_classes = PORTAL_AUTH
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        if not hasattr(user, 'check_password') or not hasattr(user, 'set_password'):
            return Response(
                {'error': 'Password change is not supported for this authentication mode'},
                status=status.HTTP_403_FORBIDDEN,
            )

        current_password = request.data.get('current_password')
        new_password = request.data.get('new_password')

        if not isinstance(current_password, str) or not current_password:
            return Response(
                {'error': 'Current password is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not isinstance(new_password, str) or not new_password:
            return Response(
                {'error': 'New password is required'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user.check_password(current_password):
            return Response(
                {'error': 'Current password is incorrect'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if len(new_password) < MIN_PASSWORD_LENGTH:
            return Response(
                {'error': f'New password must be at least {MIN_PASSWORD_LENGTH} characters long'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if new_password == current_password:
            return Response(
                {'error': 'New password must be different from current password'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(new_password, user=user)
        except ValidationError as exc:
            messages = list(exc.messages)
            return Response(
                {
                    'error': '; '.join(messages) if messages else 'New password does not meet complexity requirements',
                    'errors': messages,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(new_password)
        user.save(update_fields=['password'])

        if hasattr(request, 'session'):
            update_session_auth_hash(request, user)

        _clear_must_change_password(request, user)

        tenant_id = get_request_tenant_id(user) or ''
        try:
            AuditLog.log_from_request(
                request=request,
                organization=tenant_id,
                action=AuditLog.Action.UPDATE,
                resource_type='user_password',
                resource_id=str(user.pk),
                resource_name=getattr(user, 'username', ''),
                ext_user_id=str(user.pk),
                metadata={'username': getattr(user, 'username', '')},
            )
        except Exception:
            logger.exception('Failed to write AuditLog for password change of user %s', user.pk)

        return Response(
            {
                'changed': True,
                'must_change_password': False,
            },
            status=status.HTTP_200_OK,
        )
