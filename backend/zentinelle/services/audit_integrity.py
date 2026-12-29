"""WORM Audit Chain Verification, Signed Checkpoints & GDPR DSAR Subject Export (#588).

Pure-Python hash-chain and HMAC-SHA256 checkpoint helpers are intentionally
free of database/Django dependencies so they can be verified offline or in
unit tests without a database connection.
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

GENESIS_HASH = '0' * 64
WORM_CHECKPOINT_SCHEMA = 'zentinelle.worm.checkpoint.v1'
GDPR_DSAR_SCHEMA = 'zentinelle.gdpr.dsar.v1'
SIGNING_ALGORITHM = 'HMAC-SHA256'


def _canonical_json(payload: Any) -> str:
    """Serialize payload to deterministic compact JSON."""
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str)


def _resolve_signing_secret(secret: str = '') -> str:
    """Resolve signing key from explicit argument or Django SECRET_KEY."""
    if secret:
        return secret
    try:
        from django.conf import settings
        if settings.configured:
            return str(getattr(settings, 'SECRET_KEY', '') or '')
    except Exception:
        pass
    return ''


def compute_entry_hash(entry: dict, prev_hash: str) -> str:
    """Compute SHA-256 over ``f"{prev_hash}:{canonical_json(entry)}"``."""
    canonical = _canonical_json(entry)
    digest_input = f'{prev_hash}:{canonical}'.encode('utf-8')
    return hashlib.sha256(digest_input).hexdigest()


def build_hash_chain(
    entries: list[dict],
    *,
    genesis_hash: str = GENESIS_HASH,
) -> list[dict]:
    """Return a new list of entries annotated with ``prev_hash`` and ``entry_hash``."""
    chained: list[dict] = []
    prev_hash = genesis_hash

    for entry in entries:
        payload = {
            k: v for k, v in entry.items()
            if k not in ('prev_hash', 'entry_hash')
        }
        entry_hash = compute_entry_hash(payload, prev_hash)
        chained.append({
            **payload,
            'prev_hash': prev_hash,
            'entry_hash': entry_hash,
        })
        prev_hash = entry_hash

    return chained


def verify_hash_chain(
    chained_entries: list[dict],
    *,
    genesis_hash: str = GENESIS_HASH,
) -> dict:
    """Verify prev_hash continuity and entry_hash integrity for every link."""
    expected_prev = genesis_hash

    for index, item in enumerate(chained_entries):
        if not isinstance(item, dict):
            return {
                'valid': False,
                'checked_count': index + 1,
                'first_broken_index': index,
                'reason': f'Entry at index {index} is not a dict',
                'head_hash': expected_prev,
            }

        actual_prev = item.get('prev_hash')
        if actual_prev != expected_prev:
            return {
                'valid': False,
                'checked_count': index + 1,
                'first_broken_index': index,
                'reason': f'prev_hash mismatch at index {index}',
                'head_hash': expected_prev,
            }

        payload = {
            k: v for k, v in item.items()
            if k not in ('prev_hash', 'entry_hash')
        }
        expected_hash = compute_entry_hash(payload, expected_prev)
        actual_hash = str(item.get('entry_hash', ''))
        if not hmac.compare_digest(actual_hash, expected_hash):
            return {
                'valid': False,
                'checked_count': index + 1,
                'first_broken_index': index,
                'reason': f'entry_hash mismatch at index {index}',
                'head_hash': expected_prev,
            }

        expected_prev = expected_hash

    return {
        'valid': True,
        'checked_count': len(chained_entries),
        'first_broken_index': None,
        'reason': None,
        'head_hash': expected_prev,
    }


def _sign_checkpoint_body(body: dict, secret: str) -> str:
    canonical = _canonical_json(body).encode('utf-8')
    return hmac.new(secret.encode('utf-8'), canonical, hashlib.sha256).hexdigest()


def build_worm_checkpoint(
    tenant_id: str,
    entries: list[dict],
    *,
    secret: str = '',
    window_days: int = 30,
    genesis_hash: str = GENESIS_HASH,
    source: str = 'audit_log',
) -> dict:
    """Build an HMAC-SHA256 signed WORM checkpoint over a deterministic hash chain."""
    chained = build_hash_chain(entries, genesis_hash=genesis_hash)
    verification = verify_hash_chain(chained, genesis_hash=genesis_hash)
    head_hash = verification['head_hash']
    generated_at = datetime.now(timezone.utc).isoformat()

    body = {
        'schema': WORM_CHECKPOINT_SCHEMA,
        'tenant_id': str(tenant_id),
        'window_days': int(window_days),
        'source': source,
        'genesis_hash': genesis_hash,
        'head_hash': head_hash,
        'entry_count': len(chained),
        'first_entry_hash': chained[0]['entry_hash'] if chained else None,
        'last_entry_hash': chained[-1]['entry_hash'] if chained else None,
        'chain_valid': verification['valid'],
        'generated_at': generated_at,
        'algorithm': SIGNING_ALGORITHM,
    }
    signing_key = _resolve_signing_secret(secret)
    signature = _sign_checkpoint_body(body, signing_key)
    return {
        **body,
        'signature': signature,
    }


def verify_worm_checkpoint(checkpoint: dict, *, secret: str = '') -> bool:
    """Verify the HMAC-SHA256 signature of a WORM checkpoint using constant-time comparison."""
    if not isinstance(checkpoint, dict):
        return False
    signature = checkpoint.get('signature')
    if not isinstance(signature, str) or not signature:
        return False
    if checkpoint.get('algorithm') != SIGNING_ALGORITHM:
        return False

    body = {k: v for k, v in checkpoint.items() if k != 'signature'}
    signing_key = _resolve_signing_secret(secret)
    expected = _sign_checkpoint_body(body, signing_key)
    return hmac.compare_digest(signature, expected)


# ---------------------------------------------------------------------------
# Tenant-scoped Django services
# ---------------------------------------------------------------------------


def _serialize_audit_log_entry(row) -> dict:
    return {
        'id': str(row.id),
        'tenant_id': str(row.tenant_id),
        'timestamp': row.timestamp.isoformat() if row.timestamp else None,
        'action': row.action,
        'resource_type': row.resource_type,
        'resource_id': row.resource_id,
        'resource_name': row.resource_name,
        'ext_user_id': row.ext_user_id,
        'chain_sequence': row.chain_sequence,
        'stored_entry_hash': row.entry_hash,
        'stored_chain_hash': row.chain_hash,
    }


def _serialize_event_chain_entry(row) -> dict:
    return {
        'id': str(row.id),
        'tenant_id': str(row.tenant_id),
        'occurred_at': row.occurred_at.isoformat() if row.occurred_at else None,
        'event_type': row.event_type,
        'event_category': row.event_category,
        'user_identifier': row.user_identifier,
        'status': row.status,
        'correlation_id': row.correlation_id,
    }


def generate_tenant_worm_checkpoint(
    tenant_id: str,
    *,
    window_days: int = 30,
    limit: int = 5000,
    secret: str = '',
) -> dict:
    """Generate a signed WORM checkpoint for a single tenant's audit trail."""
    from django.utils import timezone as django_timezone

    from zentinelle.models import AuditLog, Event

    tid = str(tenant_id)
    clamped_days = max(1, min(int(window_days), 365))
    clamped_limit = max(1, min(int(limit), 50000))
    cutoff = django_timezone.now() - timedelta(days=clamped_days)

    audit_rows = list(
        AuditLog.objects.filter(
            tenant_id=tid,
            timestamp__gte=cutoff,
        ).order_by('timestamp', 'id')[:clamped_limit]
    )

    if audit_rows:
        entries = [_serialize_audit_log_entry(row) for row in audit_rows]
        source = 'audit_log'
    else:
        event_rows = list(
            Event.objects.filter(
                tenant_id=tid,
                occurred_at__gte=cutoff,
            ).order_by('occurred_at', 'id')[:clamped_limit]
        )
        entries = [_serialize_event_chain_entry(row) for row in event_rows]
        source = 'event' if event_rows else 'audit_log'

    return build_worm_checkpoint(
        tid,
        entries,
        secret=secret,
        window_days=clamped_days,
        source=source,
    )


def export_gdpr_dsar_bundle(
    tenant_id: str,
    user_id: str,
    *,
    limit_per_table: int = 5000,
) -> dict:
    """Export all tenant-scoped records for a data subject (GDPR Article 15)."""
    from zentinelle.models import AuditLog, Event, UsageMetric

    tid = str(tenant_id)
    subject_id = str(user_id).strip()
    clamped_limit = max(1, min(int(limit_per_table), 50000))

    event_rows = Event.objects.filter(
        tenant_id=tid,
        user_identifier=subject_id,
    ).order_by('occurred_at', 'id')[:clamped_limit]

    events = [
        {
            'id': str(row.id),
            'tenant_id': str(row.tenant_id),
            'endpoint_id': str(row.endpoint_id) if row.endpoint_id else None,
            'user_identifier': row.user_identifier,
            'event_type': row.event_type,
            'event_category': row.event_category,
            'status': row.status,
            'payload': row.payload,
            'correlation_id': row.correlation_id,
            'occurred_at': row.occurred_at.isoformat() if row.occurred_at else None,
            'received_at': row.received_at.isoformat() if row.received_at else None,
        }
        for row in event_rows
    ]

    metric_rows = UsageMetric.objects.filter(
        tenant_id=tid,
        user_identifier=subject_id,
    ).order_by('occurred_at', 'id')[:clamped_limit]

    usage_metrics = [
        {
            'id': str(row.id),
            'tenant_id': str(row.tenant_id),
            'endpoint_id': str(row.endpoint_id) if row.endpoint_id else None,
            'user_identifier': row.user_identifier,
            'category': row.category,
            'metric_type': row.metric_type,
            'value': str(row.value),
            'unit': row.unit,
            'tool_type': row.tool_type,
            'resource_id': row.resource_id,
            'ai_provider': row.ai_provider,
            'ai_model': row.ai_model,
            'ai_request_id': row.ai_request_id,
            'metadata': row.metadata,
            'occurred_at': row.occurred_at.isoformat() if row.occurred_at else None,
            'received_at': row.received_at.isoformat() if row.received_at else None,
        }
        for row in metric_rows
    ]

    audit_rows = AuditLog.objects.filter(
        tenant_id=tid,
        ext_user_id=subject_id,
    ).order_by('timestamp', 'id')[:clamped_limit]

    audit_logs = [
        {
            'id': str(row.id),
            'tenant_id': str(row.tenant_id),
            'ext_user_id': row.ext_user_id,
            'action': row.action,
            'resource_type': row.resource_type,
            'resource_id': row.resource_id,
            'resource_name': row.resource_name,
            'ip_address': row.ip_address,
            'user_agent': row.user_agent,
            'changes': row.changes,
            'metadata': row.metadata,
            'chain_sequence': row.chain_sequence,
            'entry_hash': row.entry_hash,
            'chain_hash': row.chain_hash,
            'timestamp': row.timestamp.isoformat() if row.timestamp else None,
        }
        for row in audit_rows
    ]

    return {
        'schema': GDPR_DSAR_SCHEMA,
        'tenant_id': tid,
        'subject_id': subject_id,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'counts': {
            'events': len(events),
            'usage_metrics': len(usage_metrics),
            'audit_logs': len(audit_logs),
            'total': len(events) + len(usage_metrics) + len(audit_logs),
        },
        'records': {
            'events': events,
            'usage_metrics': usage_metrics,
            'audit_logs': audit_logs,
        },
    }
