"""
RBAC roles for Zentinelle GRC portal.

Supports 7 least-privilege roles plus the backwards-compatible legacy
``zentinelle_operator`` alias:
- admin (zentinelle_admin): full CRUD, user/IdP/key management, compliance reports
- security_policy_author (zentinelle_security_policy_author): author & edit policies
- approver (zentinelle_approver): approve/deny held actions and policy changes
- incident_responder (zentinelle_incident_responder): triage incidents & alerts
- finops_analyst (zentinelle_finops_analyst): view/manage FinOps & budgets
- auditor (zentinelle_auditor): read-only + export audit logs
- viewer (zentinelle_viewer): read-only dashboards, no mutations, no audit export
- operator (zentinelle_operator): legacy alias with policy/approval/incident/audit perms

Check permissions with:
    from zentinelle.auth.roles import (
        has_role, has_permission, can_mutate, can_admin, can_export_audit,
        can_approve, can_manage_policies, can_manage_incidents, can_view_finops,
    )
"""
from django.contrib.auth.models import Group

ROLE_ADMIN = 'zentinelle_admin'
ROLE_OPERATOR = 'zentinelle_operator'  # Backwards-compatible legacy alias
ROLE_SECURITY_POLICY_AUTHOR = 'zentinelle_security_policy_author'
ROLE_APPROVER = 'zentinelle_approver'
ROLE_INCIDENT_RESPONDER = 'zentinelle_incident_responder'
ROLE_FINOPS_ANALYST = 'zentinelle_finops_analyst'
ROLE_AUDITOR = 'zentinelle_auditor'
ROLE_VIEWER = 'zentinelle_viewer'

ALL_ROLES = [
    ROLE_ADMIN,
    ROLE_OPERATOR,
    ROLE_SECURITY_POLICY_AUTHOR,
    ROLE_APPROVER,
    ROLE_INCIDENT_RESPONDER,
    ROLE_FINOPS_ANALYST,
    ROLE_AUDITOR,
    ROLE_VIEWER,
]

SHORT_ROLE_MAP = {
    'admin': ROLE_ADMIN,
    'operator': ROLE_OPERATOR,
    'security_policy_author': ROLE_SECURITY_POLICY_AUTHOR,
    'approver': ROLE_APPROVER,
    'incident_responder': ROLE_INCIDENT_RESPONDER,
    'finops_analyst': ROLE_FINOPS_ANALYST,
    'auditor': ROLE_AUDITOR,
    'viewer': ROLE_VIEWER,
}

ROLE_PERMISSIONS = {
    ROLE_VIEWER: frozenset({'view'}),
    ROLE_AUDITOR: frozenset({'view', 'view_audit', 'export_audit'}),
    ROLE_FINOPS_ANALYST: frozenset({'view', 'view_finops', 'manage_budgets'}),
    ROLE_INCIDENT_RESPONDER: frozenset({
        'view', 'mutate', 'manage_incidents', 'acknowledge_alerts', 'resolve_alerts',
    }),
    ROLE_APPROVER: frozenset({'view', 'mutate', 'approve'}),
    ROLE_SECURITY_POLICY_AUTHOR: frozenset({'view', 'mutate', 'manage_policies'}),
    ROLE_OPERATOR: frozenset({
        'view', 'mutate', 'manage_policies', 'approve', 'manage_incidents',
        'acknowledge_alerts', 'resolve_alerts', 'view_finops', 'view_audit', 'export_audit',
    }),
    ROLE_ADMIN: frozenset({
        'view', 'mutate', 'admin', 'manage_policies', 'approve', 'manage_incidents',
        'acknowledge_alerts', 'resolve_alerts', 'view_finops', 'manage_budgets',
        'view_audit', 'export_audit', 'manage_users', 'manage_idp', 'manage_keys',
        'manage_enrollment',
    }),
}

_ROLE_PRIORITY = [
    ROLE_ADMIN,
    ROLE_OPERATOR,
    ROLE_SECURITY_POLICY_AUTHOR,
    ROLE_APPROVER,
    ROLE_INCIDENT_RESPONDER,
    ROLE_FINOPS_ANALYST,
    ROLE_AUDITOR,
    ROLE_VIEWER,
]


def normalize_role(role: str) -> str:
    """Normalize a short or canonical role name to a canonical zentinelle_* role."""
    if not role:
        return ''
    r = str(role).strip().lower()
    if r in SHORT_ROLE_MAP:
        return SHORT_ROLE_MAP[r]
    if r in ROLE_PERMISSIONS:
        return r
    return ''


def ensure_groups_exist():
    """Create the role groups if they don't exist. Safe to call multiple times."""
    for role in ALL_ROLES:
        Group.objects.get_or_create(name=role)


def _membership_role(user, tenant_id=None) -> str:
    """Return the user's active TenantMembership role if any exists."""
    pk = getattr(user, 'pk', None)
    if not pk:
        return ''
    try:
        from zentinelle.models.identity import TenantMembership
        active = TenantMembership.objects.filter(user_id=str(pk), is_active=True)
        target_tenant = tenant_id or getattr(user, '_active_tenant_id', None)
        if target_tenant:
            membership = active.filter(tenant_id=str(target_tenant)).first()
            if membership:
                return normalize_role(membership.role) or ROLE_VIEWER
        membership = active.order_by('-is_default', 'created_at').first()
        if membership:
            return normalize_role(membership.role) or ROLE_VIEWER
    except Exception:
        return ''
    return ''


def get_role(user, tenant_id=None) -> str:
    """Return the user's effective Zentinelle role, or 'viewer' as default."""
    if not user or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', True):
        return ''

    if getattr(user, 'is_superuser', False):
        return ROLE_ADMIN

    if not hasattr(user, 'groups'):
        return ''  # Workload credentials never acquire a human portal role.

    # Multi-tenant membership role takes precedence when present.
    m_role = _membership_role(user, tenant_id=tenant_id)
    if m_role:
        return m_role

    group_names = set(user.groups.values_list('name', flat=True))
    for role in _ROLE_PRIORITY:
        if role in group_names:
            return role

    if getattr(user, 'is_staff', False):
        return ROLE_ADMIN

    return ROLE_VIEWER


def has_permission(user, perm: str, tenant_id=None) -> bool:
    """Check whether ``user`` holds the granular permission ``perm``."""
    role = get_role(user, tenant_id=tenant_id)
    if not role:
        return False
    return perm in ROLE_PERMISSIONS.get(role, frozenset())


def has_role(user, role: str, tenant_id=None) -> bool:
    """Check if user has the given role or a higher-privilege compatible role."""
    canonical_required = normalize_role(role)
    if not canonical_required:
        return False
    user_role = get_role(user, tenant_id=tenant_id)
    if not user_role:
        return False
    if user_role == ROLE_ADMIN:
        return True
    if user_role == canonical_required:
        return True
    if canonical_required == ROLE_VIEWER:
        return 'view' in ROLE_PERMISSIONS.get(user_role, frozenset())
    if canonical_required == ROLE_OPERATOR:
        return 'mutate' in ROLE_PERMISSIONS.get(user_role, frozenset())
    return False


def can_mutate(user, tenant_id=None) -> bool:
    """Can this user perform mutations (create/update/delete)?"""
    return has_permission(user, 'mutate', tenant_id=tenant_id)


def can_admin(user, tenant_id=None) -> bool:
    """Can this user perform admin actions (user management, config)?"""
    return has_permission(user, 'admin', tenant_id=tenant_id)


def can_view(user, tenant_id=None) -> bool:
    """Can this user view data?"""
    return has_permission(user, 'view', tenant_id=tenant_id)


def can_export_audit(user, tenant_id=None) -> bool:
    """Can this user export audit logs (auditor, operator, admin — NOT viewer)?"""
    return has_permission(user, 'export_audit', tenant_id=tenant_id)


def can_approve(user, tenant_id=None) -> bool:
    """Can this user approve/deny held actions and policy changes?"""
    return has_permission(user, 'approve', tenant_id=tenant_id)


def can_manage_policies(user, tenant_id=None) -> bool:
    """Can this user author and manage policies?"""
    return has_permission(user, 'manage_policies', tenant_id=tenant_id)


def can_manage_incidents(user, tenant_id=None) -> bool:
    """Can this user respond to and manage incidents/alerts?"""
    return has_permission(user, 'manage_incidents', tenant_id=tenant_id)


def can_view_finops(user, tenant_id=None) -> bool:
    """Can this user access FinOps analytics and cost views?"""
    return has_permission(user, 'view_finops', tenant_id=tenant_id)


def assign_role(user, role: str):
    """Assign a role to a user. Removes other Zentinelle roles."""
    canonical = normalize_role(role)
    if not canonical:
        raise ValueError(f'Unknown role: {role}')
    ensure_groups_exist()
    zentinelle_groups = Group.objects.filter(name__in=ALL_ROLES)
    user.groups.remove(*zentinelle_groups)

    group = Group.objects.get(name=canonical)
    user.groups.add(group)
