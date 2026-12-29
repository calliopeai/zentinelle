"""
Compliance Alert Mutations.

GraphQL mutations for acknowledging, resolving, and dismissing compliance alerts.
"""
from typing import Optional

import strawberry
from django.utils import timezone
from graphql import GraphQLError

from zentinelle.models import ComplianceAlert
from zentinelle.schema.auth_helpers import user_has_org_access
from zentinelle.schema.global_id import from_global_id
from zentinelle.services.state_machines import (InvalidStateTransitionError,
                                                validate_transition)


def _decode_id(global_or_raw_id):
    """A relay global id's raw id, or the id as given (the portal sends raw UUIDs)."""
    try:
        _type, raw_id = from_global_id(global_or_raw_id)
        if raw_id:
            return raw_id
    except Exception:
        pass
    return global_or_raw_id


@strawberry.type
class AcknowledgeComplianceAlertPayload:
    success: Optional[bool] = None
    alert_id: Optional[strawberry.ID] = None


@strawberry.type
class ResolveComplianceAlertPayload:
    success: Optional[bool] = None
    alert_id: Optional[strawberry.ID] = None


@strawberry.type
class DismissComplianceAlertPayload:
    success: Optional[bool] = None
    alert_id: Optional[strawberry.ID] = None


def acknowledge_compliance_alert(info: strawberry.types.Info, alert_id: strawberry.ID) -> AcknowledgeComplianceAlertPayload:
    user = info.context.request.user
    if not user.is_authenticated:
        raise GraphQLError("Authentication required")

    try:
        pk = _decode_id(alert_id)
        alert = ComplianceAlert.objects.get(pk=pk)
    except (ValueError, ComplianceAlert.DoesNotExist):
        raise GraphQLError("Alert not found")

    if not user_has_org_access(user, alert.tenant_id):
        raise GraphQLError("Access denied")

    try:
        validate_transition('compliance_alert', alert.status, ComplianceAlert.Status.ACKNOWLEDGED)
    except InvalidStateTransitionError as exc:
        raise GraphQLError(str(exc))

    alert.status = ComplianceAlert.Status.ACKNOWLEDGED
    # Who acted is stored as a user id string, as the REST alert views do.
    alert.acknowledged_by = str(user.pk)
    alert.acknowledged_at = timezone.now()
    alert.save(update_fields=['status', 'acknowledged_by', 'acknowledged_at', 'updated_at'])

    return AcknowledgeComplianceAlertPayload(success=True, alert_id=alert_id)


def resolve_compliance_alert(info: strawberry.types.Info, alert_id: strawberry.ID, resolution_notes: Optional[str] = None) -> ResolveComplianceAlertPayload:
    user = info.context.request.user
    if not user.is_authenticated:
        raise GraphQLError("Authentication required")

    try:
        pk = _decode_id(alert_id)
        alert = ComplianceAlert.objects.get(pk=pk)
    except (ValueError, ComplianceAlert.DoesNotExist):
        raise GraphQLError("Alert not found")

    if not user_has_org_access(user, alert.tenant_id):
        raise GraphQLError("Access denied")

    try:
        validate_transition('compliance_alert', alert.status, ComplianceAlert.Status.RESOLVED)
    except InvalidStateTransitionError as exc:
        raise GraphQLError(str(exc))

    alert.status = ComplianceAlert.Status.RESOLVED
    alert.user_id = str(user.pk)
    alert.resolved_at = timezone.now()
    if resolution_notes:
        alert.resolution_notes = resolution_notes
    alert.save(update_fields=[
        'status', 'user_id', 'resolved_at', 'resolution_notes', 'updated_at'
    ])

    return ResolveComplianceAlertPayload(success=True, alert_id=alert_id)


def dismiss_compliance_alert(info: strawberry.types.Info, alert_id: strawberry.ID, reason: Optional[str] = None) -> DismissComplianceAlertPayload:
    user = info.context.request.user
    if not user.is_authenticated:
        raise GraphQLError("Authentication required")

    try:
        pk = _decode_id(alert_id)
        alert = ComplianceAlert.objects.get(pk=pk)
    except (ValueError, ComplianceAlert.DoesNotExist):
        raise GraphQLError("Alert not found")

    if not user_has_org_access(user, alert.tenant_id):
        raise GraphQLError("Access denied")

    try:
        validate_transition('compliance_alert', alert.status, ComplianceAlert.Status.FALSE_POSITIVE)
    except InvalidStateTransitionError as exc:
        raise GraphQLError(str(exc))

    alert.status = ComplianceAlert.Status.FALSE_POSITIVE
    alert.user_id = str(user.pk)
    alert.resolved_at = timezone.now()
    if reason:
        alert.resolution_notes = f"Dismissed as false positive: {reason}"
    else:
        alert.resolution_notes = "Dismissed as false positive"
    alert.save(update_fields=[
        'status', 'user_id', 'resolved_at', 'resolution_notes', 'updated_at'
    ])

    return DismissComplianceAlertPayload(success=True, alert_id=alert_id)
