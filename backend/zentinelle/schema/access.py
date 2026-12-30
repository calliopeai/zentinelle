"""Enforce the same portal roles on every GraphQL operation."""
from graphql import GraphQLError
from strawberry.extensions import SchemaExtension

from zentinelle.auth.roles import (can_admin, can_export_audit, can_mutate,
                                   can_view)

ADMIN_OPERATIONS = {
    'createPlatformApiKey', 'revokeApiKey', 'deleteApiKey', 'updateOrganizationSettings',
    'createLegalHold', 'updateLegalHold', 'releaseLegalHold', 'deleteLegalHold',
}
AUDIT_EXPORT_OPERATIONS = {'exportAuditLogs'}
READ_OPERATIONS = {'listCompliancePacks'}


class PortalRoleExtension(SchemaExtension):
    def resolve(self, next_, root, info, *args, **kwargs):
        if info.parent_type.name in ('Query', 'Mutation') and not info.field_name.startswith('__'):
            context = info.context
            request = context.get('request') if isinstance(context, dict) else getattr(context, 'request', None)
            user = getattr(request, 'user', None)
            if user is not None and request is not None and hasattr(request, 'session'):
                active_tenant_id = request.session.get('active_tenant_id')
                if active_tenant_id:
                    setattr(user, '_active_tenant_id', active_tenant_id)
            if info.field_name in ADMIN_OPERATIONS:
                allowed = can_admin(user)
            elif info.field_name in AUDIT_EXPORT_OPERATIONS:
                allowed = can_export_audit(user)
            elif info.parent_type.name == 'Mutation' and info.field_name not in READ_OPERATIONS:
                allowed = can_mutate(user)
            else:
                allowed = can_view(user)
            if not allowed:
                # No session is a different failure from a role that is too
                # low: the portal sends the first to its login page.
                if not getattr(user, 'is_authenticated', False):
                    raise GraphQLError('Authentication required', extensions={'code': 'UNAUTHENTICATED'})
                raise GraphQLError('Permission denied', extensions={'code': 'FORBIDDEN'})
        return next_(root, info, *args, **kwargs)
