"""
User API Keys - Platform API keys for programmatic access.

These are user-created API keys for accessing the platform API,
separate from agent endpoint keys.
"""
import ipaddress
import uuid
from datetime import timedelta

from django.db import models
from django.utils import timezone

from zentinelle.models.base import Tracking
from zentinelle.utils.api_keys import PREFIX_RANDOM_CHARS, KeyPrefixes
from zentinelle.utils.api_keys import generate_api_key as _generate_api_key
from zentinelle.utils.api_keys import lookup_prefixes
from zentinelle.utils.api_keys import verify_api_key as _verify_api_key


class APIKey(Tracking):
    """
    User-created API key for platform API access.
    """

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        REVOKED = 'revoked', 'Revoked'
        EXPIRED = 'expired', 'Expired'

    class KeyType(models.TextChoices):
        USER = 'user', 'User'
        SERVICE = 'service', 'Service'

    # The only scopes anything enforces (api/views/operator.py).
    SCOPES = ('read', 'write', 'admin')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # TODO: decouple - organization FK removed (use tenant_id instead)
    tenant_id = models.CharField(max_length=255, db_index=True, blank=True, default="")

    # TODO: decouple - created_by FK removed (use user_id instead)
    user_id = models.CharField(max_length=255, db_index=True, blank=True, default="")

    # Key identification
    key_type = models.CharField(
        max_length=20,
        choices=KeyType.choices,
        default=KeyType.USER,
        db_index=True,
        help_text='user = a person\'s platform key; service = a platform-level '
                  'integration such as Astrolift calling on behalf of a tenant',
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    key_prefix = models.CharField(
        max_length=32,
        db_index=True,
        help_text='First chars of API key for identification'
    )
    key_hash = models.CharField(max_length=255)

    # Status & lifecycle
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE
    )
    expires_at = models.DateTimeField(null=True, blank=True)

    # Permissions
    scopes = models.JSONField(
        default=list,
        blank=True,
        help_text='List of scopes: ["read", "write", "admin"]'
    )

    # Rate limiting & IP allowlisting
    rate_limit = models.IntegerField(
        null=True,
        blank=True,
        help_text='Rate limit in requests per minute'
    )
    allowed_ips = models.JSONField(
        default=list,
        blank=True,
        help_text='Optional list of allowed client IPs or CIDR ranges'
    )

    # Key rotation grace window
    rotated_from = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='rotated_to',
    )
    grace_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Overlapping grace expiry for a rotated-out key'
    )

    # Usage tracking
    last_used_at = models.DateTimeField(null=True, blank=True)
    usage_count = models.IntegerField(default=0)

    class Meta:
        verbose_name = 'API Key'
        verbose_name_plural = 'API Keys'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant_id', 'status']),
            models.Index(fields=['key_prefix']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f"{self.name} ({self.key_prefix}...)"

    @classmethod
    def generate_api_key(cls, key_type: str = KeyType.USER) -> tuple[str, str, str]:
        """
        Generate a new API key.
        Returns: (full_key, key_hash, key_prefix)

        Service keys get their own prefix so they are distinguishable in logs
        and cannot be mistaken for a user key or an agent key.
        """
        prefix = (
            KeyPrefixes.SERVICE
            if key_type == cls.KeyType.SERVICE
            else KeyPrefixes.PLATFORM
        )
        return _generate_api_key(prefix=prefix, prefix_length=len(prefix) + PREFIX_RANDOM_CHARS)

    @classmethod
    def key_prefixes(cls, api_key: str) -> list[str]:
        """The stored key_prefix values `api_key` can match."""
        prefix = KeyPrefixes.SERVICE if api_key.startswith(KeyPrefixes.SERVICE) else KeyPrefixes.PLATFORM
        return lookup_prefixes(api_key, prefix, legacy_length=15)

    @classmethod
    def verify_api_key(cls, api_key: str, key_hash: str) -> bool:
        """Verify an API key against its bcrypt hash."""
        return _verify_api_key(api_key, key_hash, allow_legacy_sha256=False)

    @property
    def is_active(self) -> bool:
        """Check if key is currently usable."""
        if self.status != self.Status.ACTIVE:
            return False
        now = timezone.now()
        if self.expires_at and self.expires_at < now:
            return False
        if self.grace_expires_at and self.grace_expires_at < now:
            return False
        return True

    def is_ip_allowed(self, client_ip: str) -> bool:
        """Return True if allowed_ips is empty or client_ip matches a CIDR/IP entry."""
        if not self.allowed_ips:
            return True
        if not client_ip:
            return False
        try:
            addr = ipaddress.ip_address(client_ip.strip())
        except ValueError:
            return False
        for entry in self.allowed_ips:
            try:
                if addr in ipaddress.ip_network(str(entry).strip(), strict=False):
                    return True
            except ValueError:
                continue
        return False

    def rotate(self, grace_minutes: int = 60) -> tuple[str, 'APIKey']:
        """Mint a replacement key and set an overlapping grace window on this key."""
        raw_key, key_hash, key_prefix = self.generate_api_key(key_type=self.key_type)
        replacement = APIKey.objects.create(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            key_type=self.key_type,
            name=self.name,
            description=self.description,
            key_prefix=key_prefix,
            key_hash=key_hash,
            status=self.Status.ACTIVE,
            expires_at=self.expires_at,
            scopes=list(self.scopes or []),
            rate_limit=self.rate_limit,
            allowed_ips=list(self.allowed_ips or []),
            rotated_from=self,
        )
        self.grace_expires_at = timezone.now() + timedelta(minutes=max(0, int(grace_minutes)))
        self.save(update_fields=['grace_expires_at', 'updated_at'])
        return raw_key, replacement

    @property
    def created_by_username(self) -> str:
        """Get username of the creator."""
        return self.user_id or 'System'

    def revoke(self):
        """Revoke this API key."""
        from zentinelle.services.state_machines import validate_transition

        validate_transition('cluster_credential', self.status, self.Status.REVOKED)
        self.status = self.Status.REVOKED
        self.save(update_fields=['status', 'updated_at'])

    def record_usage(self):
        """Record API key usage."""
        self.last_used_at = timezone.now()
        self.usage_count += 1
        self.save(update_fields=['last_used_at', 'usage_count'])
