"""Deterministic state-transition validator registry for governance and FinOps lifecycles.

Pure-Python module (no Django ORM imports) so state machines can be validated
and unit-tested independently of database state, and shared across models,
services, and API views.
"""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Iterable

ALLOWED_TRANSITIONS: dict[str, dict[str, frozenset[str]]] = {
    'policy_change_set': {
        'draft': frozenset({'validated', 'rejected'}),
        'validated': frozenset({'staged', 'rejected'}),
        'staged': frozenset({'approved', 'rejected'}),
        'approved': frozenset({'promoted', 'rejected'}),
        'promoted': frozenset({'rolled_back'}),
        'rolled_back': frozenset(),
        'rejected': frozenset(),
    },
    'runtime_settings_change': {
        'draft': frozenset({'staged', 'rejected'}),
        'staged': frozenset({'approved', 'rejected'}),
        'approved': frozenset({'applied', 'rejected'}),
        'applied': frozenset({'rolled_back'}),
        'rejected': frozenset(),
        'rolled_back': frozenset(),
    },
    'approval_request': {
        'pending': frozenset({'approved', 'denied', 'expired'}),
        'approved': frozenset(),
        'denied': frozenset(),
        'expired': frozenset(),
    },
    'budget_charge': {
        'reserved': frozenset({'settled', 'released', 'expired'}),
        'settled': frozenset(),
        'released': frozenset(),
        'expired': frozenset(),
    },
    'compliance_report': {
        'pending': frozenset({'generating', 'failed'}),
        'generating': frozenset({'completed', 'failed'}),
        'completed': frozenset(),
        'failed': frozenset(),
    },
    'report': {
        'pending': frozenset({'generating', 'failed'}),
        'generating': frozenset({'complete', 'failed'}),
        'complete': frozenset(),
        'failed': frozenset(),
    },
    'incident': {
        'open': frozenset({'investigating', 'mitigating', 'resolved', 'closed'}),
        'investigating': frozenset({'mitigating', 'resolved', 'closed'}),
        'mitigating': frozenset({'resolved', 'closed'}),
        'resolved': frozenset({'closed'}),
        'closed': frozenset(),
    },
    'risk_register': {
        'identified': frozenset({'assessed', 'accepted', 'transferred', 'closed'}),
        'assessed': frozenset({'mitigating', 'accepted', 'transferred', 'closed'}),
        'mitigating': frozenset({'accepted', 'transferred', 'closed'}),
        'accepted': frozenset({'mitigating', 'closed'}),
        'transferred': frozenset({'closed'}),
        'closed': frozenset(),
    },
    'compliance_alert': {
        'open': frozenset({'acknowledged', 'investigating', 'resolved', 'false_positive'}),
        'acknowledged': frozenset({'investigating', 'resolved', 'false_positive'}),
        'investigating': frozenset({'resolved', 'false_positive'}),
        'resolved': frozenset(),
        'false_positive': frozenset(),
    },
    'cluster_credential': {
        'active': frozenset({'rotating', 'revoked', 'expired'}),
        'rotating': frozenset({'revoked', 'expired'}),
        'expired': frozenset(),
        'revoked': frozenset(),
    },
    'auth_session': {
        'active': frozenset({'expired', 'revoked'}),
        'expired': frozenset(),
        'revoked': frozenset(),
    },
}


class InvalidStateTransitionError(ValueError):
    """Raised when a governance or FinOps entity attempts a disallowed state transition."""

    def __init__(
        self,
        entity: str,
        current_state: str,
        target_state: str,
        allowed_targets: Iterable[str] = (),
        message: str | None = None,
    ) -> None:
        self.entity = entity
        self.current_state = current_state
        self.target_state = target_state
        self.allowed_targets = frozenset(allowed_targets)
        if message is None:
            if self.allowed_targets:
                allowed_str = ', '.join(sorted(self.allowed_targets))
                message = (
                    f"Cannot transition {entity} from '{current_state}' to "
                    f"'{target_state}' (allowed: {allowed_str})"
                )
            else:
                message = (
                    f"Cannot transition {entity} from '{current_state}' to "
                    f"'{target_state}' (no outgoing transitions permitted)"
                )
        super().__init__(message)


def validate_transition(entity: str, current_state: str, target_state: str) -> None:
    """Validate that ``entity`` may move from ``current_state`` to ``target_state``.

    Raises :class:`InvalidStateTransitionError` on any unknown entity, unknown
    current/target state, or disallowed transition.
    """
    transitions = ALLOWED_TRANSITIONS.get(entity)
    if transitions is None:
        raise InvalidStateTransitionError(
            entity=entity,
            current_state=current_state,
            target_state=target_state,
            allowed_targets=(),
            message=f"Cannot transition unknown entity '{entity}' from '{current_state}' to '{target_state}'",
        )
    if current_state not in transitions:
        raise InvalidStateTransitionError(
            entity=entity,
            current_state=current_state,
            target_state=target_state,
            allowed_targets=(),
            message=(
                f"Cannot transition {entity} from unknown state "
                f"'{current_state}' to '{target_state}'"
            ),
        )
    allowed = transitions[current_state]
    if target_state not in allowed:
        raise InvalidStateTransitionError(
            entity=entity,
            current_state=current_state,
            target_state=target_state,
            allowed_targets=allowed,
        )


def can_transition(entity: str, current_state: str, target_state: str) -> bool:
    """Return ``True`` if ``entity`` may transition from ``current_state`` to ``target_state``."""
    transitions = ALLOWED_TRANSITIONS.get(entity)
    if transitions is None:
        return False
    allowed = transitions.get(current_state)
    if allowed is None:
        return False
    return target_state in allowed


def is_terminal_state(entity: str, state: str) -> bool:
    """Return ``True`` if ``state`` is a terminal state for ``entity`` (no outgoing transitions)."""
    transitions = ALLOWED_TRANSITIONS.get(entity)
    if transitions is None:
        raise ValueError(f"Unknown state machine entity: '{entity}'")
    if state not in transitions:
        raise ValueError(f"Unknown state '{state}' for entity '{entity}'")
    return len(transitions[state]) == 0


def validate_budget_charge_amount(amount_usd: int | float | Decimal) -> None:
    """Ensure a budget charge amount is a finite, non-negative numeric value."""
    if isinstance(amount_usd, bool) or not isinstance(amount_usd, (int, float, Decimal)):
        raise ValueError('Budget charge amount must be a finite non-negative number')
    if isinstance(amount_usd, Decimal):
        if not amount_usd.is_finite():
            raise ValueError('Budget charge amount must be finite (NaN/Inf rejected)')
        if amount_usd < 0:
            raise ValueError('Budget charge amount cannot be negative')
        return
    if not math.isfinite(amount_usd):
        raise ValueError('Budget charge amount must be finite (NaN/Inf rejected)')
    if amount_usd < 0:
        raise ValueError('Budget charge amount cannot be negative')
