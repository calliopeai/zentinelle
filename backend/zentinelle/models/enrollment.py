"""
Short-lived, single-use enrollment tokens for agent registration without
static shared bootstrap secrets.
"""
import hashlib
import secrets
import uuid
from datetime import timedelta

from django.db import models
from django.db.models import F
from django.utils import timezone

from zentinelle.models.base import Tracking


class EnrollmentToken(Tracking):
    """Short-lived, single-use (or bounded-use) enrollment token per tenant."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant_id = models.CharField(max_length=255, db_index=True)
    token_hash = models.CharField(max_length=128, unique=True)
    token_prefix = models.CharField(max_length=24)
    label = models.CharField(max_length=255, blank=True, default='')
    allowed_agent_types = models.JSONField(default=list, blank=True)
    max_uses = models.PositiveIntegerField(default=1)
    use_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False)
    created_by = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant_id', 'revoked']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f"et_{self.token_prefix}... ({self.tenant_id})"

    @property
    def is_valid(self) -> bool:
        if self.revoked:
            return False
        if self.expires_at <= timezone.now():
            return False
        if self.use_count >= self.max_uses:
            return False
        return True

    @classmethod
    def generate(
        cls,
        tenant_id: str,
        ttl_minutes: int = 15,
        allowed_agent_types=None,
        max_uses: int = 1,
        label: str = '',
        created_by: str = '',
    ) -> tuple[str, 'EnrollmentToken']:
        raw_secret = secrets.token_urlsafe(32)
        raw_token = f"et_{raw_secret}"
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        record = cls.objects.create(
            tenant_id=tenant_id,
            token_hash=token_hash,
            token_prefix=raw_secret[:12],
            label=label,
            allowed_agent_types=list(allowed_agent_types or []),
            max_uses=max(1, int(max_uses)),
            expires_at=timezone.now() + timedelta(minutes=max(1, int(ttl_minutes))),
            created_by=created_by,
        )
        return raw_token, record

    @classmethod
    def consume(cls, raw_token: str, agent_type: str = None):
        """Atomically validate and consume an enrollment token.

        Returns (tenant_id, record) or (None, None).
        """
        if not raw_token or not raw_token.startswith('et_'):
            return None, None
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        candidate = cls.objects.filter(token_hash=token_hash).first()
        if candidate is None:
            return None, None
        if (
            agent_type
            and candidate.allowed_agent_types
            and agent_type not in candidate.allowed_agent_types
        ):
            return None, None

        now = timezone.now()
        claimed = cls.objects.filter(
            pk=candidate.pk,
            revoked=False,
            expires_at__gt=now,
            use_count__lt=F('max_uses'),
        ).update(
            use_count=F('use_count') + 1,
            used_at=now,
        )
        if not claimed:
            return None, None
        record = cls.objects.get(pk=candidate.pk)
        return record.tenant_id, record
