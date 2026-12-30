"""
Enterprise identity models for multi-tenant portal membership, per-tenant IdP
configurations (OIDC / SAML 2.0), SCIM 2.0 provisioning tokens, and TOTP MFA.

Note: zentinelle models are routed to the ``zentinelle`` database alias while
Django's ``auth_user`` table lives on ``default``. User references therefore
use ``user_id = CharField(...)`` rather than cross-database ForeignKeys.
"""
import hashlib
import secrets
import uuid

from django.db import models
from django.utils import timezone

from zentinelle.models.base import Tracking


class TenantMembership(Tracking):
    """Associates a Django portal user with a specific tenant and RBAC role."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.CharField(max_length=255, db_index=True)
    tenant_id = models.CharField(max_length=255, db_index=True)
    role = models.CharField(max_length=64, default='zentinelle_viewer')
    scoped_teams = models.JSONField(default=list, blank=True)
    scoped_projects = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        unique_together = [('user_id', 'tenant_id')]
        ordering = ['-is_default', 'created_at']
        indexes = [
            models.Index(fields=['user_id', 'is_active']),
            models.Index(fields=['tenant_id', 'is_active']),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.tenant_id} ({self.role})"


class TenantIdentityProvider(Tracking):
    """Per-tenant SSO identity provider configuration (OIDC or SAML 2.0)."""

    class Protocol(models.TextChoices):
        OIDC = 'oidc', 'OIDC'
        SAML = 'saml', 'SAML 2.0'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant_id = models.CharField(max_length=255, db_index=True)
    protocol = models.CharField(
        max_length=16,
        choices=Protocol.choices,
        default=Protocol.OIDC,
    )
    name = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)
    issuer = models.CharField(max_length=512, blank=True, default='')
    client_id = models.CharField(max_length=255, blank=True, default='')
    client_secret = models.CharField(max_length=512, blank=True, default='')
    discovery_url = models.CharField(max_length=1024, blank=True, default='')
    sso_url = models.CharField(max_length=1024, blank=True, default='')
    entity_id = models.CharField(max_length=512, blank=True, default='')
    x509_cert = models.TextField(blank=True, default='')
    role_claim = models.CharField(max_length=128, blank=True, default='role')
    tenant_claim = models.CharField(max_length=128, blank=True, default='org_id')
    role_mapping = models.JSONField(default=dict, blank=True)
    require_mfa = models.BooleanField(default=False)

    class Meta:
        ordering = ['tenant_id', 'name']
        indexes = [
            models.Index(fields=['tenant_id', 'protocol', 'enabled']),
        ]

    def __str__(self):
        return f"{self.tenant_id}:{self.protocol}:{self.name}"


class UserMFADevice(Tracking):
    """TOTP MFA device and hashed recovery codes for a portal user."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=128, default='Authenticator App')
    secret = models.CharField(max_length=128)
    is_active = models.BooleanField(default=False)
    last_used_step = models.BigIntegerField(null=True, blank=True)
    recovery_code_hashes = models.JSONField(default=list, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user_id', 'is_active']),
        ]

    def __str__(self):
        return f"MFA({self.user_id}, active={self.is_active})"


class SCIMToken(Tracking):
    """Per-tenant bearer token for SCIM 2.0 user and group provisioning."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255, default='SCIM Provisioning')
    token_hash = models.CharField(max_length=128, unique=True)
    token_prefix = models.CharField(max_length=24)
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant_id', 'is_active']),
        ]

    def __str__(self):
        return f"scim_{self.token_prefix}... ({self.tenant_id})"

    @classmethod
    def generate(cls, tenant_id: str, name: str = 'SCIM Provisioning') -> tuple[str, 'SCIMToken']:
        raw_secret = secrets.token_urlsafe(36)
        raw_token = f"scim_{raw_secret}"
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        record = cls.objects.create(
            tenant_id=tenant_id,
            name=name,
            token_hash=token_hash,
            token_prefix=raw_secret[:12],
            is_active=True,
        )
        return raw_token, record

    @classmethod
    def authenticate(cls, raw_token: str):
        if not raw_token or not raw_token.startswith('scim_'):
            return None
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        record = cls.objects.filter(token_hash=token_hash, is_active=True).first()
        if record is not None:
            cls.objects.filter(pk=record.pk).update(last_used_at=timezone.now())
        return record
