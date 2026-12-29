"""Tests for operator password change endpoint and ensure_admin management command (#495)."""
import io
import os
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from zentinelle.api.views.password import must_change_password_cache_key
from zentinelle.auth.roles import ROLE_ADMIN, get_role
from zentinelle.models import AuditLog

CHANGE_PASSWORD_URL = '/api/zentinelle/v1/auth/change-password'
ME_URL = '/api/zentinelle/v1/auth/me'


@override_settings(AUTH_MODE='local')
class ChangePasswordViewTests(TestCase):
    """Tests for POST /api/zentinelle/v1/auth/change-password."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.old_password = 'InitialOperatorPass!99'
        self.new_password = 'RotatedOperatorPass!42'
        self.user = get_user_model().objects.create_user(
            username='operator-one',
            email='operator@example.test',
            password=self.old_password,
            is_staff=True,
        )
        self.client = APIClient()
        self.client.force_login(self.user)

    def test_unauthenticated_request_is_rejected(self):
        anon = APIClient()
        response = anon.post(
            CHANGE_PASSWORD_URL,
            {'current_password': self.old_password, 'new_password': self.new_password},
            format='json',
        )
        self.assertIn(response.status_code, (401, 403))

    def test_wrong_current_password_returns_400(self):
        response = self.client.post(
            CHANGE_PASSWORD_URL,
            {'current_password': 'WrongCurrentPass!99', 'new_password': self.new_password},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))
        self.assertFalse(self.user.check_password(self.new_password))

    def test_missing_fields_return_400(self):
        for payload in (
            {},
            {'current_password': self.old_password},
            {'new_password': self.new_password},
            {'current_password': '', 'new_password': self.new_password},
            {'current_password': self.old_password, 'new_password': ''},
        ):
            response = self.client.post(CHANGE_PASSWORD_URL, payload, format='json')
            self.assertEqual(response.status_code, 400, payload)

    def test_short_new_password_returns_400(self):
        response = self.client.post(
            CHANGE_PASSWORD_URL,
            {'current_password': self.old_password, 'new_password': 'Short1!abc'},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('12', response.json()['error'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    def test_weak_new_password_fails_django_validation(self):
        response = self.client.post(
            CHANGE_PASSWORD_URL,
            {'current_password': self.old_password, 'new_password': '12345678901234'},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    def test_same_password_returns_400(self):
        response = self.client.post(
            CHANGE_PASSWORD_URL,
            {'current_password': self.old_password, 'new_password': self.old_password},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    def test_valid_password_change_updates_password_session_flag_and_audit(self):
        cache.set(must_change_password_cache_key(self.user.pk), True, timeout=None)
        session = self.client.session
        session['must_change_password'] = True
        session.save()

        response = self.client.post(
            CHANGE_PASSWORD_URL,
            {'current_password': self.old_password, 'new_password': self.new_password},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {'changed': True, 'must_change_password': False})

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))
        self.assertFalse(self.user.check_password(self.old_password))

        # Session auth hash updated so the operator remains signed in.
        me_response = self.client.get(ME_URL)
        self.assertEqual(me_response.status_code, 200)
        self.assertEqual(me_response.json()['user']['username'], 'operator-one')

        # must_change_password flags cleared.
        self.assertIsNone(cache.get(must_change_password_cache_key(self.user.pk)))
        self.assertFalse(self.client.session.get('must_change_password', False))

        # AuditLog entry recorded.
        audit = AuditLog.objects.filter(
            action=AuditLog.Action.UPDATE,
            resource_type='user_password',
            resource_id=str(self.user.pk),
        ).first()
        self.assertIsNotNone(audit)


class EnsureAdminCommandTests(TestCase):
    """Tests for python manage.py ensure_admin."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.User = get_user_model()

    def test_creates_new_admin_idempotently_without_overwriting_password(self):
        out1 = io.StringIO()
        call_command(
            'ensure_admin',
            '--username', 'ops-admin',
            '--email', 'ops@example.test',
            '--password', 'FirstStrongAdminPass!1',
            '--tenant-id', 'tenant-alpha',
            stdout=out1,
        )

        user = self.User.objects.get(username='ops-admin')
        self.assertEqual(user.email, 'ops@example.test')
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertEqual(get_role(user), ROLE_ADMIN)
        self.assertTrue(user.check_password('FirstStrongAdminPass!1'))

        # Second run with a different password must NOT overwrite without --reset-password.
        out2 = io.StringIO()
        call_command(
            'ensure_admin',
            '--username', 'ops-admin',
            '--email', 'ops@example.test',
            '--password', 'SecondDifferentPass!2',
            stdout=out2,
        )

        user.refresh_from_db()
        self.assertTrue(user.check_password('FirstStrongAdminPass!1'))
        self.assertFalse(user.check_password('SecondDifferentPass!2'))
        self.assertIn('unchanged', out2.getvalue().lower())

    def test_reset_password_updates_existing_user_password(self):
        call_command(
            'ensure_admin',
            '--username', 'ops-reset',
            '--password', 'FirstStrongAdminPass!1',
            stdout=io.StringIO(),
        )
        call_command(
            'ensure_admin',
            '--username', 'ops-reset',
            '--password', 'ResetStrongAdminPass!9',
            '--reset-password',
            stdout=io.StringIO(),
        )

        user = self.User.objects.get(username='ops-reset')
        self.assertTrue(user.check_password('ResetStrongAdminPass!9'))
        self.assertFalse(user.check_password('FirstStrongAdminPass!1'))

    def test_rejects_empty_password(self):
        with mock.patch.dict(os.environ, {'ZENTINELLE_ADMIN_PASSWORD': ''}, clear=False):
            with self.assertRaises(CommandError):
                call_command('ensure_admin', '--username', 'empty-pw-admin', stdout=io.StringIO())
        self.assertFalse(self.User.objects.filter(username='empty-pw-admin').exists())

    def test_rejects_short_password(self):
        with self.assertRaises(CommandError):
            call_command(
                'ensure_admin',
                '--username', 'short-pw-admin',
                '--password', 'TooShort1!',
                stdout=io.StringIO(),
            )
        self.assertFalse(self.User.objects.filter(username='short-pw-admin').exists())

    def test_generate_password_creates_strong_24_char_password(self):
        out = io.StringIO()
        call_command(
            'ensure_admin',
            '--username', 'gen-admin',
            '--generate-password',
            stdout=out,
        )

        output = out.getvalue()
        self.assertIn('ONE-TIME NOTICE', output)
        match = re.search(r'Generated password for admin user "gen-admin": (\S+)', output)
        self.assertIsNotNone(match, output)
        generated = match.group(1)
        self.assertEqual(len(generated), 24)

        user = self.User.objects.get(username='gen-admin')
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(generated))
        self.assertTrue(cache.get(must_change_password_cache_key(user.pk)))

    def test_reads_configuration_from_environment_variables(self):
        env = {
            'ZENTINELLE_ADMIN_USERNAME': 'env-admin',
            'ZENTINELLE_ADMIN_EMAIL': 'env-admin@example.test',
            'ZENTINELLE_ADMIN_PASSWORD': 'EnvStrongAdminPass!77',
            'ZENTINELLE_DEFAULT_TENANT_ID': 'tenant-env',
        }
        with mock.patch.dict(os.environ, env, clear=False):
            call_command('ensure_admin', stdout=io.StringIO())

        user = self.User.objects.get(username='env-admin')
        self.assertEqual(user.email, 'env-admin@example.test')
        self.assertTrue(user.check_password('EnvStrongAdminPass!77'))
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_active)

    def test_restores_admin_flags_and_role_without_changing_password(self):
        existing = self.User.objects.create_user(
            username='demoted-admin',
            password='KeptExistingPass!88',
            is_staff=False,
            is_superuser=False,
            is_active=False,
        )
        call_command('ensure_admin', '--username', 'demoted-admin', stdout=io.StringIO())

        existing.refresh_from_db()
        self.assertTrue(existing.is_staff)
        self.assertTrue(existing.is_superuser)
        self.assertTrue(existing.is_active)
        self.assertEqual(get_role(existing), ROLE_ADMIN)
        self.assertTrue(existing.check_password('KeptExistingPass!88'))
