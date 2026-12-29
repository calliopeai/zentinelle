"""Tests for GRC register, cluster/credential, report, and auth-session state machines (#587)."""
import unittest
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from zentinelle.models import (APIKey, ComplianceAlert, GatewayCredential,
                               GatewayRegistration, Incident,
                               LicenseComplianceReport, Report, Risk)
from zentinelle.services.state_machines import (ALLOWED_TRANSITIONS,
                                                InvalidStateTransitionError,
                                                can_transition,
                                                is_terminal_state,
                                                validate_transition)
from zentinelle.tasks.reports import generate_report

NEW_ENTITIES = (
    'compliance_report',
    'report',
    'incident',
    'risk_register',
    'compliance_alert',
    'cluster_credential',
    'auth_session',
)


class GRCRegisterStateMachineUnitTests(unittest.TestCase):
    """Pure-Python exhaustive verification of GRC, credential, report & session state machines."""

    def test_exhaustive_transitions_for_all_new_entities(self):
        for entity in NEW_ENTITIES:
            self.assertIn(entity, ALLOWED_TRANSITIONS)
            transitions = ALLOWED_TRANSITIONS[entity]
            states = set(transitions.keys())
            for current_state, allowed_targets in transitions.items():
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

    def test_terminal_state_immutability(self):
        expected_terminals = {
            'compliance_report': {'completed', 'failed'},
            'report': {'complete', 'failed'},
            'incident': {'closed'},
            'risk_register': {'closed'},
            'compliance_alert': {'resolved', 'false_positive'},
            'cluster_credential': {'expired', 'revoked'},
            'auth_session': {'expired', 'revoked'},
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

    def test_compliance_report_specific_guards(self):
        for src, dst in (
            ('pending', 'generating'),
            ('pending', 'failed'),
            ('generating', 'completed'),
            ('generating', 'failed'),
        ):
            validate_transition('compliance_report', src, dst)
        for src, dst in (
            ('pending', 'completed'),
            ('pending', 'pending'),
            ('generating', 'pending'),
            ('generating', 'generating'),
            ('completed', 'generating'),
            ('completed', 'failed'),
            ('completed', 'completed'),
            ('failed', 'generating'),
            ('failed', 'completed'),
            ('failed', 'pending'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('compliance_report', src, dst)

    def test_report_specific_guards(self):
        for src, dst in (
            ('pending', 'generating'),
            ('pending', 'failed'),
            ('generating', 'complete'),
            ('generating', 'failed'),
        ):
            validate_transition('report', src, dst)
        for src, dst in (
            ('pending', 'complete'),
            ('generating', 'pending'),
            ('complete', 'generating'),
            ('complete', 'failed'),
            ('failed', 'generating'),
            ('failed', 'complete'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('report', src, dst)

    def test_incident_specific_guards(self):
        for src, dst in (
            ('open', 'investigating'),
            ('open', 'mitigating'),
            ('open', 'resolved'),
            ('open', 'closed'),
            ('investigating', 'mitigating'),
            ('investigating', 'resolved'),
            ('investigating', 'closed'),
            ('mitigating', 'resolved'),
            ('mitigating', 'closed'),
            ('resolved', 'closed'),
        ):
            validate_transition('incident', src, dst)
        for src, dst in (
            ('closed', 'open'),
            ('closed', 'investigating'),
            ('closed', 'mitigating'),
            ('closed', 'resolved'),
            ('closed', 'closed'),
            ('resolved', 'open'),
            ('resolved', 'investigating'),
            ('resolved', 'mitigating'),
            ('mitigating', 'open'),
            ('mitigating', 'investigating'),
            ('investigating', 'open'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('incident', src, dst)

    def test_risk_register_specific_guards(self):
        for src, dst in (
            ('identified', 'assessed'),
            ('identified', 'accepted'),
            ('identified', 'transferred'),
            ('identified', 'closed'),
            ('assessed', 'mitigating'),
            ('assessed', 'accepted'),
            ('assessed', 'transferred'),
            ('assessed', 'closed'),
            ('mitigating', 'accepted'),
            ('mitigating', 'transferred'),
            ('mitigating', 'closed'),
            ('accepted', 'mitigating'),
            ('accepted', 'closed'),
            ('transferred', 'closed'),
        ):
            validate_transition('risk_register', src, dst)
        for src, dst in (
            ('closed', 'identified'),
            ('closed', 'assessed'),
            ('closed', 'mitigating'),
            ('closed', 'accepted'),
            ('closed', 'transferred'),
            ('closed', 'closed'),
            ('assessed', 'identified'),
            ('mitigating', 'identified'),
            ('mitigating', 'assessed'),
            ('transferred', 'mitigating'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('risk_register', src, dst)

    def test_compliance_alert_specific_guards(self):
        for src, dst in (
            ('open', 'acknowledged'),
            ('open', 'investigating'),
            ('open', 'resolved'),
            ('open', 'false_positive'),
            ('acknowledged', 'investigating'),
            ('acknowledged', 'resolved'),
            ('acknowledged', 'false_positive'),
            ('investigating', 'resolved'),
            ('investigating', 'false_positive'),
        ):
            validate_transition('compliance_alert', src, dst)
        for src, dst in (
            ('resolved', 'open'),
            ('resolved', 'acknowledged'),
            ('resolved', 'investigating'),
            ('resolved', 'false_positive'),
            ('false_positive', 'open'),
            ('false_positive', 'acknowledged'),
            ('false_positive', 'resolved'),
            ('investigating', 'open'),
            ('acknowledged', 'open'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('compliance_alert', src, dst)

    def test_cluster_credential_specific_guards(self):
        for src, dst in (
            ('active', 'rotating'),
            ('active', 'revoked'),
            ('active', 'expired'),
            ('rotating', 'revoked'),
            ('rotating', 'expired'),
        ):
            validate_transition('cluster_credential', src, dst)
        for src, dst in (
            ('rotating', 'active'),
            ('rotating', 'rotating'),
            ('active', 'active'),
            ('revoked', 'active'),
            ('revoked', 'rotating'),
            ('revoked', 'expired'),
            ('revoked', 'revoked'),
            ('expired', 'active'),
            ('expired', 'rotating'),
            ('expired', 'revoked'),
            ('expired', 'expired'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('cluster_credential', src, dst)

    def test_auth_session_specific_guards(self):
        for target in ('expired', 'revoked'):
            validate_transition('auth_session', 'active', target)
        for src, dst in (
            ('active', 'active'),
            ('expired', 'active'),
            ('expired', 'revoked'),
            ('expired', 'expired'),
            ('revoked', 'active'),
            ('revoked', 'expired'),
            ('revoked', 'revoked'),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition('auth_session', src, dst)

    def test_unknown_states_rejected(self):
        for entity in NEW_ENTITIES:
            self.assertFalse(can_transition(entity, 'bogus_state', 'closed'))
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition(entity, 'bogus_state', 'closed')
            first_state = next(iter(ALLOWED_TRANSITIONS[entity]))
            self.assertFalse(can_transition(entity, first_state, 'bogus_target'))
            with self.assertRaises(InvalidStateTransitionError):
                validate_transition(entity, first_state, 'bogus_target')


class GRCRegisterStateMachineModelGuardTests(TestCase):
    """Django model and task guard tests for #587 state machines."""

    def test_state_tables_match_model_text_choices(self):
        self.assertEqual(
            set(ALLOWED_TRANSITIONS['compliance_report'].keys()),
            {choice.value for choice in LicenseComplianceReport.Status},
        )
        self.assertEqual(
            set(ALLOWED_TRANSITIONS['report'].keys()),
            {choice.value for choice in Report.Status},
        )
        self.assertEqual(
            set(ALLOWED_TRANSITIONS['incident'].keys()),
            {choice.value for choice in Incident.Status},
        )
        self.assertEqual(
            set(ALLOWED_TRANSITIONS['risk_register'].keys()),
            {choice.value for choice in Risk.RiskStatus},
        )
        self.assertEqual(
            set(ALLOWED_TRANSITIONS['compliance_alert'].keys()),
            {choice.value for choice in ComplianceAlert.Status},
        )

    def test_api_key_revoke_blocks_double_revoke_and_expired_revoke(self):
        _, key_hash, key_prefix = APIKey.generate_api_key()
        key = APIKey.objects.create(
            tenant_id='tenant-a',
            name='CI Key',
            key_prefix=key_prefix,
            key_hash=key_hash,
            status=APIKey.Status.ACTIVE,
        )
        key.revoke()
        self.assertEqual(key.status, APIKey.Status.REVOKED)

        with self.assertRaises(InvalidStateTransitionError) as ctx:
            key.revoke()
        self.assertEqual(ctx.exception.entity, 'cluster_credential')
        self.assertEqual(ctx.exception.current_state, APIKey.Status.REVOKED)

        expired = APIKey.objects.create(
            tenant_id='tenant-a',
            name='Expired Key',
            key_prefix=key_prefix,
            key_hash=key_hash,
            status=APIKey.Status.EXPIRED,
        )
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            expired.revoke()
        self.assertEqual(ctx.exception.entity, 'cluster_credential')
        self.assertEqual(ctx.exception.current_state, APIKey.Status.EXPIRED)

    def test_gateway_credential_revoke_enforces_cluster_credential_state_machine(self):
        reg = GatewayRegistration.objects.create(name='gw-sm-test', tenant_ids=['tenant-a'])

        # Active -> revoked succeeds once, then double-revoke is blocked
        _, cred = GatewayCredential.mint(reg)
        self.assertEqual(cred.status, 'active')
        cred.revoke()
        self.assertEqual(cred.status, 'revoked')
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            cred.revoke()
        self.assertEqual(ctx.exception.entity, 'cluster_credential')
        self.assertEqual(ctx.exception.current_state, 'revoked')

        # Rotating (future expires_at) -> revoked succeeds
        _, rotating = GatewayCredential.mint(reg)
        rotating.expires_at = timezone.now() + timedelta(minutes=10)
        rotating.save(update_fields=['expires_at'])
        self.assertEqual(rotating.status, 'rotating')
        rotating.revoke()
        self.assertEqual(rotating.status, 'revoked')

        # Expired -> revoked is blocked
        _, expired = GatewayCredential.mint(reg)
        expired.expires_at = timezone.now() - timedelta(seconds=1)
        expired.save(update_fields=['expires_at'])
        self.assertEqual(expired.status, 'expired')
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            expired.revoke()
        self.assertEqual(ctx.exception.entity, 'cluster_credential')
        self.assertEqual(ctx.exception.current_state, 'expired')

    def test_generate_report_blocks_regenerating_terminal_report(self):
        completed = Report.objects.create(
            tenant_id='tenant-a',
            report_type=Report.ReportType.AUDIT_TRAIL,
            status=Report.Status.COMPLETE,
        )
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            generate_report(completed.id)
        self.assertEqual(ctx.exception.entity, 'report')
        self.assertEqual(ctx.exception.current_state, Report.Status.COMPLETE)
        completed.refresh_from_db()
        self.assertEqual(completed.status, Report.Status.COMPLETE)

        failed = Report.objects.create(
            tenant_id='tenant-a',
            report_type=Report.ReportType.AUDIT_TRAIL,
            status=Report.Status.FAILED,
        )
        with self.assertRaises(InvalidStateTransitionError) as ctx:
            generate_report(failed.id)
        self.assertEqual(ctx.exception.entity, 'report')
        self.assertEqual(ctx.exception.current_state, Report.Status.FAILED)
        failed.refresh_from_db()
        self.assertEqual(failed.status, Report.Status.FAILED)
