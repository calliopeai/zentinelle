"""
SCIM 2.0 provisioning endpoints (RFC 7643 / RFC 7644) scoped strictly per tenant.

Endpoints:
- GET, POST              /api/zentinelle/v1/scim/v2/Users
- GET, PUT, PATCH, DELETE /api/zentinelle/v1/scim/v2/Users/<id>
- GET, POST              /api/zentinelle/v1/scim/v2/Groups

Deprovisioning a user (PATCH active=false, PUT active=false, or DELETE) disables
their TenantMembership for that tenant, disables the Django User if they have no
other active tenant memberships, and immediately revokes all active Django sessions.
"""
import logging
import re

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from rest_framework import authentication, exceptions, status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.auth.roles import (ALL_ROLES, ROLE_VIEWER, assign_role,
                                   normalize_role)
from zentinelle.models.identity import SCIMToken, TenantMembership

logger = logging.getLogger(__name__)
User = get_user_model()

SCIM_USER_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:User'
SCIM_GROUP_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:Group'
SCIM_LIST_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:ListResponse'


def revoke_user_sessions(user) -> int:
    """Immediately revoke all active Django sessions belonging to ``user``."""
    target_uid = str(user.pk)
    revoked = 0
    for session in Session.objects.all():
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get('_auth_user_id', '')) == target_uid:
            session.delete()
            revoked += 1
    return revoked


class _SCIMPrincipal:
    is_authenticated = True
    is_active = True

    def __init__(self, token: SCIMToken):
        self.token = token
        self.tenant_id = token.tenant_id


class SCIMBearerAuthentication(authentication.BaseAuthentication):
    keyword = 'Bearer'

    def authenticate(self, request):
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None
        raw = header[len('Bearer '):].strip()
        token = SCIMToken.authenticate(raw)
        if token is None:
            raise exceptions.AuthenticationFailed('Invalid SCIM bearer token')
        request.scim_tenant_id = token.tenant_id
        return (_SCIMPrincipal(token), token)

    def authenticate_header(self, request):
        return self.keyword


class IsSCIMAuthenticated(BasePermission):
    def has_permission(self, request, view):
        return isinstance(getattr(request, 'user', None), _SCIMPrincipal)


def _serialize_scim_user(user, membership: TenantMembership) -> dict:
    return {
        'schemas': [SCIM_USER_SCHEMA],
        'id': str(user.pk),
        'userName': user.username,
        'name': {
            'givenName': user.first_name,
            'familyName': user.last_name,
        },
        'emails': [{'value': user.email, 'primary': True}] if user.email else [],
        'active': bool(user.is_active and membership.is_active),
        'roles': [{'value': membership.role, 'primary': True}],
    }


def _extract_role_from_scim_payload(data: dict, default: str = ROLE_VIEWER) -> str:
    roles = data.get('roles') or []
    if isinstance(roles, list):
        for entry in roles:
            val = entry.get('value') if isinstance(entry, dict) else entry
            canonical = normalize_role(val)
            if canonical:
                return canonical
    elif isinstance(roles, str):
        canonical = normalize_role(roles)
        if canonical:
            return canonical
    return default


def _extract_email_from_scim_payload(data: dict) -> str:
    emails = data.get('emails') or []
    if isinstance(emails, list) and emails:
        first = emails[0]
        if isinstance(first, dict):
            return str(first.get('value', '')).strip()
        if isinstance(first, str):
            return first.strip()
    return str(data.get('email', '')).strip()


def _deprovision_user_in_tenant(user, membership: TenantMembership):
    membership.is_active = False
    membership.save(update_fields=['is_active', 'updated_at'])

    has_other_active = TenantMembership.objects.filter(
        user_id=str(user.pk),
        is_active=True,
    ).exists()
    if not has_other_active and user.is_active:
        user.is_active = False
        user.save(update_fields=['is_active'])

    revoked_count = revoke_user_sessions(user)
    logger.info(
        'SCIM deprovisioned user %s from tenant %s (revoked %d sessions)',
        user.username, membership.tenant_id, revoked_count,
    )


def _users_by_id(memberships) -> dict:
    pks = []
    for m in memberships:
        try:
            pks.append(int(m.user_id))
        except (TypeError, ValueError):
            pks.append(m.user_id)
    if not pks:
        return {}
    return {str(u.pk): u for u in User.objects.filter(pk__in=pks)}


class SCIMUsersView(APIView):
    """SCIM 2.0 /Users collection endpoint scoped to the authenticated tenant."""

    authentication_classes = [SCIMBearerAuthentication]
    permission_classes = [IsSCIMAuthenticated]

    def get(self, request):
        tenant_id = request.scim_tenant_id
        memberships = list(TenantMembership.objects.filter(tenant_id=tenant_id))
        user_map = _users_by_id(memberships)

        scim_filter = request.GET.get('filter', '').strip()
        target_username = None
        if scim_filter:
            match = re.match(r'^userName\s+eq\s+"([^"]+)"$', scim_filter, re.IGNORECASE)
            if match:
                target_username = match.group(1)

        resources = []
        for m in memberships:
            u = user_map.get(str(m.user_id))
            if u is None:
                continue
            if target_username is not None and u.username != target_username:
                continue
            resources.append(_serialize_scim_user(u, m))
        return Response({
            'schemas': [SCIM_LIST_SCHEMA],
            'totalResults': len(resources),
            'startIndex': 1,
            'itemsPerPage': len(resources),
            'Resources': resources,
        })

    def post(self, request):
        tenant_id = request.scim_tenant_id
        data = request.data
        username = str(data.get('userName', '')).strip()
        if not username:
            return Response(
                {'schemas': ['urn:ietf:params:scim:api:messages:2.0:Error'], 'detail': 'userName is required', 'status': '400'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        name = data.get('name') or {}
        first_name = str(name.get('givenName', '')).strip()
        last_name = str(name.get('familyName', '')).strip()
        email = _extract_email_from_scim_payload(data) or (username if '@' in username else '')
        active = bool(data.get('active', True))
        role = _extract_role_from_scim_payload(data, default=ROLE_VIEWER)

        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'is_active': active,
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        else:
            user.email = email or user.email
            user.first_name = first_name or user.first_name
            user.last_name = last_name or user.last_name
            user.is_active = active
            user.save(update_fields=['email', 'first_name', 'last_name', 'is_active'])

        assign_role(user, role)
        membership, _ = TenantMembership.objects.update_or_create(
            user_id=str(user.pk),
            tenant_id=tenant_id,
            defaults={'role': role, 'is_active': active},
        )

        if not active:
            _deprovision_user_in_tenant(user, membership)

        return Response(_serialize_scim_user(user, membership), status=status.HTTP_201_CREATED)


class SCIMUserDetailView(APIView):
    """SCIM 2.0 /Users/<id> resource endpoint scoped strictly to the authenticated tenant."""

    authentication_classes = [SCIMBearerAuthentication]
    permission_classes = [IsSCIMAuthenticated]

    def _get_membership_and_user(self, request, user_id):
        membership = TenantMembership.objects.filter(
            tenant_id=request.scim_tenant_id,
            user_id=str(user_id),
        ).first()
        if membership is None:
            return None, None
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            return None, None
        return membership, user

    def get(self, request, user_id):
        membership, user = self._get_membership_and_user(request, user_id)
        if membership is None:
            return Response({'detail': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(_serialize_scim_user(user, membership))

    def put(self, request, user_id):
        membership, user = self._get_membership_and_user(request, user_id)
        if membership is None:
            return Response({'detail': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        data = request.data
        name = data.get('name') or {}
        if 'givenName' in name:
            user.first_name = str(name['givenName'])
        if 'familyName' in name:
            user.last_name = str(name['familyName'])
        email = _extract_email_from_scim_payload(data)
        if email:
            user.email = email

        if 'roles' in data:
            role = _extract_role_from_scim_payload(data, default=membership.role)
            membership.role = role
            assign_role(user, role)

        active = data.get('active', True)
        if active is False:
            user.save(update_fields=['first_name', 'last_name', 'email'])
            membership.save(update_fields=['role', 'updated_at'])
            _deprovision_user_in_tenant(user, membership)
        else:
            user.is_active = True
            user.save(update_fields=['first_name', 'last_name', 'email', 'is_active'])
            membership.is_active = True
            membership.save(update_fields=['role', 'is_active', 'updated_at'])

        return Response(_serialize_scim_user(user, membership))

    def patch(self, request, user_id):
        membership, user = self._get_membership_and_user(request, user_id)
        if membership is None:
            return Response({'detail': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        operations = request.data.get('Operations') or []
        deprovision = False

        for op in operations:
            path = str(op.get('path', '')).strip().lower()
            value = op.get('value')
            if path == 'active':
                if value is False or str(value).lower() == 'false':
                    deprovision = True
                elif value is True or str(value).lower() == 'true':
                    user.is_active = True
                    membership.is_active = True
            elif path == '' and isinstance(value, dict):
                if 'active' in value:
                    if value['active'] is False or str(value['active']).lower() == 'false':
                        deprovision = True
                    else:
                        user.is_active = True
                        membership.is_active = True
                if 'roles' in value:
                    role = _extract_role_from_scim_payload(value, default=membership.role)
                    membership.role = role
                    assign_role(user, role)
            elif path == 'roles':
                role = _extract_role_from_scim_payload({'roles': value}, default=membership.role)
                membership.role = role
                assign_role(user, role)
            elif path == 'name.givenname' and isinstance(value, str):
                user.first_name = value
            elif path == 'name.familyname' and isinstance(value, str):
                user.last_name = value

        user.save(update_fields=['first_name', 'last_name', 'is_active'])
        membership.save(update_fields=['role', 'is_active', 'updated_at'])

        if deprovision:
            _deprovision_user_in_tenant(user, membership)

        return Response(_serialize_scim_user(user, membership))

    def delete(self, request, user_id):
        membership, user = self._get_membership_and_user(request, user_id)
        if membership is None:
            return Response({'detail': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        _deprovision_user_in_tenant(user, membership)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SCIMGroupsView(APIView):
    """SCIM 2.0 /Groups endpoint mapping Zentinelle RBAC roles per tenant."""

    authentication_classes = [SCIMBearerAuthentication]
    permission_classes = [IsSCIMAuthenticated]

    def get(self, request):
        tenant_id = request.scim_tenant_id
        memberships = list(
            TenantMembership.objects.filter(
                tenant_id=tenant_id, is_active=True
            )
        )
        user_map = _users_by_id(memberships)
        resources = []
        for role_name in ALL_ROLES:
            members = []
            for m in memberships:
                if m.role == role_name:
                    u = user_map.get(str(m.user_id))
                    if u is not None:
                        members.append({'value': str(u.pk), 'display': u.username})
            resources.append({
                'schemas': [SCIM_GROUP_SCHEMA],
                'id': role_name,
                'displayName': role_name,
                'members': members,
            })

        return Response({
            'schemas': [SCIM_LIST_SCHEMA],
            'totalResults': len(resources),
            'startIndex': 1,
            'itemsPerPage': len(resources),
            'Resources': resources,
        })

    def post(self, request):
        tenant_id = request.scim_tenant_id
        display_name = str(request.data.get('displayName', '')).strip()
        canonical_role = normalize_role(display_name)
        if not canonical_role:
            return Response(
                {'detail': f'Unknown role group: {display_name!r}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        members = request.data.get('members') or []
        updated = []
        for member in members:
            uid = member.get('value') if isinstance(member, dict) else member
            membership = TenantMembership.objects.filter(
                tenant_id=tenant_id, user_id=str(uid), is_active=True
            ).first()
            user = User.objects.filter(pk=uid).first() if membership is not None else None
            if membership is not None and user is not None:
                membership.role = canonical_role
                membership.save(update_fields=['role', 'updated_at'])
                assign_role(user, canonical_role)
                updated.append({'value': str(user.pk), 'display': user.username})

        return Response(
            {
                'schemas': [SCIM_GROUP_SCHEMA],
                'id': canonical_role,
                'displayName': canonical_role,
                'members': updated,
            },
            status=status.HTTP_201_CREATED,
        )
