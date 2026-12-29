"""Tests for governance & FinOps change-control state machine hardening (#576)."""
import math
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from zentinelle.models import (AgentEndpoint, ApprovalRequest, BudgetAccount,
                               BudgetCharge, Policy, PolicyChangeSet,
                               RuntimeSettingsChange)
from zentinelle.services.approvals import decide_approval_request
from zentinelle.services.budget_reconciliation import (
    clear_provider_usage_verifiers, reconcile_charge, reconcile_reported_usage,
    register_provider_usage_verifier)
from zentinelle.services.policy_rollout import (promote_change_set,
                                                rollback_change_set)
from zentinelle.services.runtime_settings_changes import apply_change
from zentinelle.services.state_machines import (ALLOWED_TRANSITIONS,
                                                InvalidStateTransitionError,
                                                can_transition,
                                                is_terminal_state,
                                                validate_budget_charge_amount,
                                                validate_transition)


class StateMachineRegistryUnitTests(unittest.TestCase):
    """Pure-Python exhaustive verification of governance & FinOps state machines."""

    def test_exhaustive_transitions_for_all_entities(self):
        for entity, transitions in ALLOWED_TRANSITIONS.items():
            states = set(transitions.keys())
            for current_state, allowed_targets in transitions.items():
                # Every allowed target must be a known state in the entity table.
                self.assertTrue(
                    allowed_targets.issubset(states),
                    f'{entity}.{current_state} references unknown targets: {allowed_targets - states}',
                )
                for target_state in states:
                    if target_state in allowed_targets:
                        self.assertTrue(can_transition(entity, current_state, target_state))
                        validate_transition(entity, current_state, target_state)
                    else:
                        self.assertFalse(can_transition(entity, current_state, target_state))
                        with self.assertRaises(InvalidStateTransitionError) as ctx:
                            validate_transition(entity, current_state, target_state)
                        err = ctx.exception
                        self.assertIsInstance(err, ValueError)
                        self.assertEqual(err.entity, entity)
                        self.assertEqual(err.current_state, current_state)
                        self.assertEqual(err.target_state, target_state)
                        self.assertEqual(err.allowed_targets, allowed_targets)

    def test_terminal_states_have_no_outgoing_transitions(self):
        expected_terminals = {
            'policy_change_set': {'rolled_back', 'rejected'},
            'runtime_settings_change': {'rejected', 'rolled_back'},
            'approval_request': {'approved', 'denied', 'expired'},
            'budget_charge': {'settled', 'released', 'expired'},
        }
        for entity, terminals in expected_terminals.items():
            all_states = set(ALLOWED_TRANSITIONS[entity].keys())
            for state in all_states:
                if state in terminals:
                    self.assertTrue(is_terminal_state(entity, state))
                    for target in all_states:
                        self.assertFalse(can_transition(entity, state, target))
                        with self.assertRaises(InvalidStateTransitionError) as ctx:
                            validate_transition(entity, state, target)
                        self.assertEqual(ctx.exception.allowed_targets, frozenset())
                else:
                    self.assertFalse(is_terminal_state(entity, state))

    def test_policy_change_set_specific_guards(self):
        # Valid happy path
        for src, dst in (
            ('draft', 'validated'),
            ('validated', 'staged'),
            ('staged', 'approved'),
            ('approved', 'promoted'),
            ('promoted', 'rolled_back'),
        ):
            validate_transition('policy_change_set', src, dst)
        # Blocks double-promote, post-rejection promote, stage skipping
        for src, dst in (
            ('promoted', 'promoted'),
            ('rejected', 'promoted'),
            ('rejected', 'approved'),
            ('rolled_back', 'promoted'),
            ('draft', 'promoted'),
            ('draft', 'approved'),
            ('staged', 'promoted'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('policy_change_set', src, dst)

    def test_runtime_settings_change_specific_guards(self):
        for src, dst in (
            ('draft', 'staged'),
            ('staged', 'approved'),
            ('approved', 'applied'),
            ('applied', 'rolled_back'),
        ):
            validate_transition('runtime_settings_change', src, dst)
        for src, dst in (
            ('applied', 'applied'),
            ('rejected', 'applied'),
            ('rolled_back', 'applied'),
            ('draft', 'applied'),
            ('staged', 'applied'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('runtime_settings_change', src, dst)

    def test_approval_request_specific_guards(self):
        for target in ('approved', 'denied', 'expired'):
            validate_transition('approval_request', 'pending', target)
        # Blocks double-decision & post-expiry approval/denial
        for src, dst in (
            ('approved', 'approved'),
            ('approved', 'denied'),
            ('denied', 'approved'),
            ('denied', 'denied'),
            ('expired', 'approved'),
            ('expired', 'denied'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('approval_request', src, dst)

    def test_budget_charge_specific_guards(self):
        for target in ('settled', 'released', 'expired'):
            validate_transition('budget_charge', 'reserved', target)
        # Blocks double-settle & post-release settle
        for src, dst in (
            ('settled', 'settled'),
            ('settled', 'released'),
            ('released', 'settled'),
            ('released', 'released'),
            ('expired', 'settled'),
            ('expired', 'released'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('budget_charge', src, dst)

    def test_unknown_entity_and_unknown_states_rejected(self):
        self.assertFalse(can_transition('nonexistent_entity', 'draft', 'approved'))
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            validate_transition('nonexistent_entity', 'draft', 'approved')
        self.assertEqual(ctx.exception.entity, 'nonexistent_entity')
        self.assertEqual(ctx.exception.allowed_targets, frozenset())

        self.assertFalse(can_transition('policy_change_set', 'unknown_state', 'validated'))
        with self.assertRaises(InvalidStateTransitionError):
            validate_transition('policy_change_set', 'unknown_state', 'validated')

        self.assertFalse(can_transition('policy_change_set', 'draft', 'unknown_target'))
        with self.assertRaises(InvalidStateTransitionError):
            validate_transition('policy_change_set', 'draft', 'unknown_target')

        with self.assertRaises(ValueError):
            is_terminal_state('nonexistent_entity', 'draft')
        with self.assertRaises(ValueError):
            is_terminal_state('policy_change_set', 'unknown_state')

    def test_validate_budget_charge_amount(self):
        # Zero and positive amounts allowed
        for valid in (0, 0.0, 1, 0.00000001, 42.5, Decimal('0'), Decimal('0.00000001'), Decimal('1234.56')):
            validate_budget_charge_amount(valid)

        # Negative, NaN, Inf, bool, and non-numeric values rejected
        invalid_values = (
            -1,
            -0.01,
            Decimal('-0.00000001'),
            Decimal('-10'),
            float('nan'),
            float('inf'),
            float('-inf'),
            math.nan,
            math.inf,
            -math.inf,
            Decimal('NaN'),
            Decimal('sNaN'),
            Decimal('Infinity'),
            Decimal('-Infinity'),
            True,
            False,
            None,
            '1.00',
        )
        for invalid in invalid_values:
            with self.assertRaises(ValueError, msg=f'Expected ValueError for {invalid!r}'):
                validate_budget_charge_amount(invalid)


class GovernanceStateMachineModelServiceTests(TestCase):
    """Django model and service tests verifying state-machine enforcement."""

    def setUp(self):
        register_provider_usage_verifier(
            'fixture', lambda usage, tenant, request_id: usage.get('attestation') == 'trusted',
        )

    def tearDown(self):
        clear_provider_usage_verifiers()

    def test_policy_change_set_blocks_double_promote_and_post_terminal_mutations(self):
        policy = Policy.objects.create(
            tenant_id='tenant-a', name='Models', policy_type='model_restriction',
            config={'allowed_models': ['gpt-4']},
        )
        change = PolicyChangeSet.objects.create(
            tenant_id='tenant-a',
            title='Upgrade model list',
            changes=[{'policy_id': str(policy.id), 'config': {'allowed_models': ['gpt-5']}}],
            base_versions={str(policy.id): policy.version},
        )
        change.transition(PolicyChangeSet.Status.VALIDATED, actor='reviewer')
        change.transition(PolicyChangeSet.Status.STAGED, actor='operator')
        change.transition(PolicyChangeSet.Status.APPROVED, actor='approver')

        promoted = promote_change_set(change.id, 'tenant-a', actor='admin')
        self.assertEqual(promoted.status, PolicyChangeSet.Status.PROMOTED)

        # Double-promote is blocked
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            promote_change_set(promoted.id, 'tenant-a', actor='admin')
        self.assertEqual(ctx.exception.entity, 'policy_change_set')
        self.assertEqual(ctx.exception.current_state, PolicyChangeSet.Status.PROMOTED)
        self.assertEqual(ctx.exception.target_state, PolicyChangeSet.Status.PROMOTED)

        # Rollback succeeds once, then terminal state blocks any further mutation
        rolled_back = rollback_change_set(promoted.id, 'tenant-a', actor='admin')
        self.assertEqual(rolled_back.status, PolicyChangeSet.Status.ROLLED_BACK)
        with self.assertRaises(InvalidStateTransitionError):
            rollback_change_set(rolled_back.id, 'tenant-a', actor='admin')
        with self.assertRaises(InvalidStateTransitionError):
            rolled_back.transition(PolicyChangeSet.Status.APPROVED, actor='admin')

    def test_policy_change_set_blocks_post_rejection_promote(self):
        change = PolicyChangeSet.objects.create(tenant_id='tenant-a', title='Rejected draft')
        change.transition(PolicyChangeSet.Status.REJECTED, actor='reviewer')
        with self.assertRaises(InvalidStateTransitionError):
            change.transition(PolicyChangeSet.Status.VALIDATED, actor='reviewer')
        with self.assertRaises(InvalidStateTransitionError):
            promote_change_set(change.id, 'tenant-a', actor='admin')

    def test_runtime_settings_change_blocks_double_apply_and_post_rejection(self):
        change = RuntimeSettingsChange.objects.create(
            tenant_id='tenant-a', settings={'assistant_model': 'gpt-5'}, base_revision=0,
        )
        change.transition(RuntimeSettingsChange.Status.STAGED, actor='operator')
        change.transition(RuntimeSettingsChange.Status.APPROVED, actor='admin')

        applied = apply_change(change.id, 'tenant-a', actor='admin')
        self.assertEqual(applied.status, RuntimeSettingsChange.Status.APPLIED)

        # Double-apply is blocked
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            apply_change(applied.id, 'tenant-a', actor='admin')
        self.assertEqual(ctx.exception.entity, 'runtime_settings_change')
        self.assertEqual(ctx.exception.current_state, RuntimeSettingsChange.Status.APPLIED)
        self.assertEqual(ctx.exception.target_state, RuntimeSettingsChange.Status.APPLIED)

        # Post-rejection apply is blocked
        rejected = RuntimeSettingsChange.objects.create(
            tenant_id='tenant-a', settings={'assistant_model': 'gpt-5'}, base_revision=1,
        )
        rejected.transition(RuntimeSettingsChange.Status.REJECTED, actor='admin')
        with self.assertRaises(InvalidStateTransitionError):
            apply_change(rejected.id, 'tenant-a', actor='admin')

    def test_approval_request_blocks_double_decision_and_post_expiry_approval(self):
        endpoint = AgentEndpoint.objects.create(
            tenant_id='tenant-a', agent_id='agent-1', name='Agent 1',
        )
        req = ApprovalRequest.objects.create(
            tenant_id='tenant-a',
            endpoint_id_ext=str(endpoint.pk),
            subject='user-1',
            action='tool:bash',
            context_digest='a' * 64,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        decided = decide_approval_request(
            tenant_id='tenant-a', request_id=req.pk, approve=True, decided_by='admin-1',
        )
        self.assertEqual(decided.status, ApprovalRequest.Status.APPROVED)

        # Double-decision (approve or deny) is blocked
        for approve in (True, False):
            with self.assertRaises(InvalidStateTransitionError) as ctx:
                decide_approval_request(
                    tenant_id='tenant-a', request_id=req.pk, approve=approve, decided_by='admin-2',
                )
            self.assertEqual(ctx.exception.entity, 'approval_request')
            self.assertEqual(ctx.exception.current_state, ApprovalRequest.Status.APPROVED)

        # Post-expiry approval/denial is blocked
        expired = ApprovalRequest.objects.create(
            tenant_id='tenant-a',
            endpoint_id_ext=str(endpoint.pk),
            subject='user-1',
            action='tool:bash',
            context_digest='b' * 64,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        for approve in (True, False):
            with self.assertRaises(InvalidStateTransitionError) as ctx:
                decide_approval_request(
                    tenant_id='tenant-a', request_id=expired.pk, approve=approve, decided_by='admin-1',
                )
            self.assertEqual(ctx.exception.entity, 'approval_request')
            self.assertEqual(ctx.exception.current_state, ApprovalRequest.EXPIRED)

    def test_budget_reconciliation_rejects_negative_and_non_finite_amounts(self):
        account = BudgetAccount.objects.create(
            tenant_id='tenant-a', policy_id_ext=uuid.uuid4(), period=date.today(),
            committed_usd=Decimal('1.00'),
        )
        charge = BudgetCharge.objects.create(
            tenant_id='tenant-a', endpoint_id_ext=uuid.uuid4(), request_id='req-val',
            amount_usd=Decimal('1.00'), account_ids=[account.id],
        )
        for bad_billed in ('-0.01', 'NaN', 'Infinity', '-Infinity'):
            with self.assertRaises(ValueError):
                reconcile_charge(
                    charge.id,
                    tenant_id='tenant-a',
                    provider_usage={
                        'provider': 'fixture',
                        'request_id': 'req-val',
                        'attestation': 'trusted',
                        'billed_usd': bad_billed,
                    },
                )
        with self.assertRaises(ValueError):
            reconcile_reported_usage(
                tenant_id='tenant-a',
                endpoint_id=charge.endpoint_id_ext,
                request_id='req-val',
                cost=Decimal('-0.50'),
            )
