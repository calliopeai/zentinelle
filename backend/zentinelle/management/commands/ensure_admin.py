"""
Idempotent management command to ensure an operator admin account exists.

Usage:
    python manage.py ensure_admin --username admin --email admin@example.com --password '...'
    python manage.py ensure_admin --generate-password
    python manage.py ensure_admin --username admin --password '...' --reset-password
"""
import logging
import os
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from zentinelle.api.views.password import (MIN_PASSWORD_LENGTH,
                                           must_change_password_cache_key)
from zentinelle.auth.roles import ROLE_ADMIN, assign_role
from zentinelle.models import AuditLog

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Idempotently ensure an operator admin user exists without overwriting existing passwords.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--username',
            default=None,
            help='Admin username (or env ZENTINELLE_ADMIN_USERNAME, default: admin).',
        )
        parser.add_argument(
            '--email',
            default=None,
            help='Admin email address (or env ZENTINELLE_ADMIN_EMAIL).',
        )
        parser.add_argument(
            '--password',
            default=None,
            help='Admin password (or env ZENTINELLE_ADMIN_PASSWORD). Must be at least 12 characters.',
        )
        parser.add_argument(
            '--tenant-id',
            dest='tenant_id',
            default=None,
            help='Default tenant ID for audit attribution (or env ZENTINELLE_DEFAULT_TENANT_ID, default: default).',
        )
        parser.add_argument(
            '--reset-password',
            action='store_true',
            default=False,
            help='Explicitly overwrite the password of an existing admin user.',
        )
        parser.add_argument(
            '--generate-password',
            action='store_true',
            default=False,
            help='Generate a secure 24-character random password and print a one-time notice.',
        )

    def handle(self, *args, **options):
        username = (
            options.get('username')
            or os.environ.get('ZENTINELLE_ADMIN_USERNAME')
            or 'admin'
        ).strip()
        if not username:
            raise CommandError('Admin username cannot be empty.')

        email = options.get('email')
        if email is None:
            email = os.environ.get('ZENTINELLE_ADMIN_EMAIL', '')
        email = email.strip()

        tenant_id = (
            options.get('tenant_id')
            or os.environ.get('ZENTINELLE_DEFAULT_TENANT_ID')
            or 'default'
        ).strip()

        reset_password = bool(options.get('reset_password', False))

        User = get_user_model()
        user = User.objects.filter(username=username).first()

        if user is None:
            candidate = User(username=username, email=email)
            password, was_generated = self._resolve_and_validate_password(options, user=candidate)
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                is_staff=True,
                is_superuser=True,
                is_active=True,
            )
            assign_role(user, ROLE_ADMIN)

            if was_generated:
                self._mark_must_change_password(user)
                self._print_generated_password_notice(username, password)

            self._record_audit(tenant_id, user, AuditLog.Action.CREATE, generated=was_generated)
            self.stdout.write(
                self.style.SUCCESS(f'Created admin user "{username}" (tenant={tenant_id}).')
            )
            return

        updated_fields = []
        if not user.is_staff:
            user.is_staff = True
            updated_fields.append('is_staff')
        if not user.is_superuser:
            user.is_superuser = True
            updated_fields.append('is_superuser')
        if not user.is_active:
            user.is_active = True
            updated_fields.append('is_active')
        if email and user.email != email:
            user.email = email
            updated_fields.append('email')

        if updated_fields:
            user.save(update_fields=updated_fields)

        assign_role(user, ROLE_ADMIN)

        if reset_password:
            password, was_generated = self._resolve_and_validate_password(options, user=user)
            user.set_password(password)
            user.save(update_fields=['password'])

            if was_generated:
                self._mark_must_change_password(user)
                self._print_generated_password_notice(username, password)

            self._record_audit(
                tenant_id,
                user,
                AuditLog.Action.UPDATE,
                generated=was_generated,
                password_reset=True,
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f'Updated admin user "{username}" and reset password (tenant={tenant_id}).'
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f'Admin user "{username}" already exists; password unchanged (tenant={tenant_id}).'
            )
        )

    def _resolve_and_validate_password(self, options, user=None):
        """Return (password, was_generated), raising CommandError if empty or weak."""
        if options.get('generate_password'):
            return secrets.token_urlsafe(18), True

        password = options.get('password')
        if password is None:
            password = os.environ.get('ZENTINELLE_ADMIN_PASSWORD', '')

        if not password:
            raise CommandError(
                'Refusing to set an empty password. Provide --password, set '
                'ZENTINELLE_ADMIN_PASSWORD, or pass --generate-password.'
            )

        if len(password) < MIN_PASSWORD_LENGTH:
            raise CommandError(
                f'Password must be at least {MIN_PASSWORD_LENGTH} characters long '
                f'(got {len(password)}).'
            )

        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc

        return password, False

    def _mark_must_change_password(self, user):
        try:
            cache.set(must_change_password_cache_key(user.pk), True, timeout=None)
        except Exception:
            logger.debug('Could not set must_change_password cache key for user %s', user.pk)

    def _print_generated_password_notice(self, username, password):
        self.stdout.write(
            self.style.WARNING(
                f'ONE-TIME NOTICE: Generated password for admin user "{username}": {password}\n'
                'Store this password securely and rotate it via POST /api/zentinelle/v1/auth/change-password.'
            )
        )

    def _record_audit(self, tenant_id, user, action, generated=False, password_reset=False):
        try:
            AuditLog.log(
                tenant_id=tenant_id,
                action=action,
                resource_type='admin_user',
                resource_id=str(user.pk),
                resource_name=user.username,
                ext_user_id=str(user.pk),
                metadata={
                    'username': user.username,
                    'generated_password': generated,
                    'password_reset': password_reset,
                },
            )
        except Exception:
            logger.debug('Could not write AuditLog for ensure_admin on user %s', user.username)
