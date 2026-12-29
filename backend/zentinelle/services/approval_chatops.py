"""Enterprise Approval Workflows: Quorum, SLA Evaluation & ChatOps Dispatch (#586).

Pure-Python quorum/SLA evaluator, ChatOps payload formatters for Slack Block Kit,
Microsoft Teams Adaptive Card 1.4, and PagerDuty Events API v2, plus an SSRF-safe
webhook dispatcher.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

SUPPORTED_CHATOPS_CHANNELS = ('slack', 'teams', 'pagerduty')

_DECISION_ALIASES = {
    'approve': 'approved',
    'approved': 'approved',
    'deny': 'denied',
    'denied': 'denied',
}

_PAGERDUTY_SEVERITIES = {'critical', 'error', 'warning', 'info'}


def _parse_iso_utc(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp (or datetime) into a timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError('Timestamp string cannot be empty')
        if raw.endswith('Z') or raw.endswith('z'):
            raw = f'{raw[:-1]}+00:00'
        dt = datetime.fromisoformat(raw)
    else:
        raise ValueError(f'Unsupported timestamp type: {type(value).__name__}')

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_decision(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    return _DECISION_ALIASES.get(raw.strip().lower())


def evaluate_approval_quorum(
    decisions: list[dict],
    *,
    required_quorum: int = 1,
    deny_overrides: bool = True,
    requester_id: str | None = None,
    allow_self_approve: bool = False,
    expires_at: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Deterministically evaluate multi-approver quorum and SLA expiry.

    Pure Python, zero database dependencies.

    Rules:
    - Deduplicates decisions by ``approver_id`` (latest decision per unique approver).
    - Rejects self-approvals when ``allow_self_approve=False`` and
      ``approver_id == requester_id``.
    - If ``deny_overrides=True`` and any valid decision is ``"denied"``, returns
      ``status="denied"``.
    - If valid ``"approved"`` count >= ``max(1, required_quorum)``, returns
      ``status="approved"``.
    - If still pending and ``expires_at`` < ``now``, returns ``status="expired"``.
    - Otherwise returns ``status="pending"``.
    """
    approvals_required = max(1, int(required_quorum))
    current_time = _parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)

    expired = False
    if expires_at is not None and expires_at != '':
        expires_dt = _parse_iso_utc(expires_at)
        expired = expires_dt < current_time

    # Deduplicate by approver_id keeping the latest decision per unique approver.
    # If timestamps are present on both entries, the later timestamp wins;
    # otherwise, the later position in the input list wins.
    latest_by_approver: dict[str, tuple[datetime | None, int, str]] = {}
    for idx, entry in enumerate(decisions or []):
        if not isinstance(entry, dict):
            continue
        raw_approver = entry.get('approver_id')
        if raw_approver is None or str(raw_approver).strip() == '':
            continue
        approver_id = str(raw_approver).strip()

        normalized = _normalize_decision(entry.get('decision'))
        if normalized is None:
            continue

        entry_ts: datetime | None = None
        raw_ts = entry.get('decided_at') or entry.get('timestamp')
        if raw_ts is not None and raw_ts != '':
            entry_ts = _parse_iso_utc(raw_ts)

        prev = latest_by_approver.get(approver_id)
        if prev is None:
            latest_by_approver[approver_id] = (entry_ts, idx, normalized)
        else:
            prev_ts, prev_idx, _ = prev
            if prev_ts is not None and entry_ts is not None:
                if entry_ts > prev_ts or (entry_ts == prev_ts and idx >= prev_idx):
                    latest_by_approver[approver_id] = (entry_ts, idx, normalized)
            else:
                latest_by_approver[approver_id] = (entry_ts, idx, normalized)

    requester_norm = str(requester_id).strip() if requester_id is not None and str(requester_id).strip() else None

    approvals_received = 0
    denials_received = 0
    rejected_self_approvals = 0

    for approver_id, (_, _, decision) in latest_by_approver.items():
        if not allow_self_approve and requester_norm is not None and approver_id == requester_norm:
            rejected_self_approvals += 1
            continue
        if decision == 'approved':
            approvals_received += 1
        elif decision == 'denied':
            denials_received += 1

    remaining = max(0, approvals_required - approvals_received)

    if deny_overrides and denials_received > 0:
        status = 'denied'
    elif approvals_received >= approvals_required:
        status = 'approved'
    elif expired:
        status = 'expired'
    else:
        status = 'pending'

    return {
        'status': status,
        'approvals_received': approvals_received,
        'approvals_required': approvals_required,
        'denials_received': denials_received,
        'remaining': remaining,
        'rejected_self_approvals': rejected_self_approvals,
        'expired': expired,
    }


def _approvals_console_url(console_url: str) -> str:
    base = (console_url or '').strip().rstrip('/')
    return f'{base}/approvals' if base else '/approvals'


def _extract_approval_fields(approval: dict) -> dict[str, str]:
    data = approval if isinstance(approval, dict) else {}
    return {
        'request_id': str(data.get('request_id') or data.get('id') or 'unknown'),
        'agent_id': str(data.get('agent_id') or 'unknown'),
        'action': str(data.get('action') or 'unknown'),
        'policy': str(data.get('policy_name') or data.get('policy') or data.get('policy_id') or 'default'),
        'requester': str(data.get('requester_id') or data.get('user_id') or 'unknown'),
        'reason': str(data.get('reason') or ''),
        'sla': str(data.get('expires_at') or data.get('sla') or 'unspecified'),
        'severity': str(data.get('severity') or 'warning').strip().lower(),
        'required_quorum': str(data.get('required_quorum') or 1),
    }


def build_slack_approval_payload(approval: dict, *, console_url: str = '') -> dict:
    """Build a Slack Block Kit message payload for an approval request."""
    fields = _extract_approval_fields(approval)
    approvals_url = _approvals_console_url(console_url)

    blocks: list[dict] = [
        {
            'type': 'header',
            'text': {
                'type': 'plain_text',
                'text': f"Approval Required: {fields['action']}"[:150],
                'emoji': True,
            },
        },
        {
            'type': 'section',
            'fields': [
                {'type': 'mrkdwn', 'text': f"*Agent:*\n`{fields['agent_id']}`"},
                {'type': 'mrkdwn', 'text': f"*Action:*\n`{fields['action']}`"},
                {'type': 'mrkdwn', 'text': f"*Policy:*\n{fields['policy']}"},
                {'type': 'mrkdwn', 'text': f"*SLA / Expires:*\n{fields['sla']}"},
            ],
        },
    ]

    if fields['reason']:
        blocks.append({
            'type': 'section',
            'text': {
                'type': 'mrkdwn',
                'text': f"*Reason:* {fields['reason'][:2000]}",
            },
        })

    blocks.append({
        'type': 'context',
        'elements': [
            {
                'type': 'mrkdwn',
                'text': (
                    f"Request ID: `{fields['request_id']}` | "
                    f"Requester: `{fields['requester']}` | "
                    f"Quorum: `{fields['required_quorum']}`"
                ),
            }
        ],
    })

    blocks.append({
        'type': 'actions',
        'elements': [
            {
                'type': 'button',
                'text': {
                    'type': 'plain_text',
                    'text': 'Review Approval',
                    'emoji': True,
                },
                'style': 'primary',
                'url': approvals_url,
                'action_id': 'zentinelle_open_approval',
            }
        ],
    })

    return {
        'text': f"Approval required for agent {fields['agent_id']} action {fields['action']}",
        'blocks': blocks,
    }


def build_teams_approval_payload(approval: dict, *, console_url: str = '') -> dict:
    """Build a Microsoft Teams Adaptive Card 1.4 webhook payload."""
    fields = _extract_approval_fields(approval)
    approvals_url = _approvals_console_url(console_url)

    facts = [
        {'title': 'Request ID', 'value': fields['request_id']},
        {'title': 'Agent', 'value': fields['agent_id']},
        {'title': 'Action', 'value': fields['action']},
        {'title': 'Policy', 'value': fields['policy']},
        {'title': 'Requester', 'value': fields['requester']},
        {'title': 'Quorum Required', 'value': fields['required_quorum']},
        {'title': 'SLA / Expires', 'value': fields['sla']},
    ]
    if fields['reason']:
        facts.append({'title': 'Reason', 'value': fields['reason'][:1000]})

    return {
        'type': 'message',
        'attachments': [
            {
                'contentType': 'application/vnd.microsoft.card.adaptive',
                'contentUrl': None,
                'content': {
                    '$schema': 'http://adaptivecards.io/schemas/adaptive-card.json',
                    'type': 'AdaptiveCard',
                    'version': '1.4',
                    'body': [
                        {
                            'type': 'TextBlock',
                            'size': 'Medium',
                            'weight': 'Bolder',
                            'text': f"Zentinelle Approval Required: {fields['action']}",
                        },
                        {
                            'type': 'FactSet',
                            'facts': facts,
                        },
                    ],
                    'actions': [
                        {
                            'type': 'Action.OpenUrl',
                            'title': 'Review Approval',
                            'url': approvals_url,
                        }
                    ],
                },
            }
        ],
    }


def build_pagerduty_approval_payload(
    approval: dict,
    *,
    routing_key: str,
    console_url: str = '',
) -> dict:
    """Build a PagerDuty Events API v2 trigger payload for an approval request."""
    fields = _extract_approval_fields(approval)
    approvals_url = _approvals_console_url(console_url)

    severity = fields['severity'] if fields['severity'] in _PAGERDUTY_SEVERITIES else 'warning'

    return {
        'routing_key': routing_key,
        'event_action': 'trigger',
        'dedup_key': f"zentinelle-approval-{fields['request_id']}",
        'payload': {
            'summary': (
                f"Approval required: {fields['agent_id']} -> {fields['action']} "
                f"(policy: {fields['policy']})"
            )[:1024],
            'severity': severity,
            'source': fields['agent_id'] or 'zentinelle',
            'custom_details': {
                'request_id': fields['request_id'],
                'agent_id': fields['agent_id'],
                'action': fields['action'],
                'policy': fields['policy'],
                'requester': fields['requester'],
                'reason': fields['reason'],
                'expires_at': fields['sla'],
                'required_quorum': fields['required_quorum'],
            },
        },
        'links': [
            {
                'href': approvals_url,
                'text': 'Review Approval in Zentinelle Console',
            }
        ],
    }


def build_chatops_approval_payload(
    channel: str,
    approval: dict,
    *,
    console_url: str = '',
    routing_key: str = '',
) -> dict:
    """Dispatch to the channel-specific approval payload builder."""
    normalized = (channel or '').strip().lower()
    if normalized == 'slack':
        return build_slack_approval_payload(approval, console_url=console_url)
    if normalized == 'teams':
        return build_teams_approval_payload(approval, console_url=console_url)
    if normalized == 'pagerduty':
        return build_pagerduty_approval_payload(
            approval,
            routing_key=routing_key,
            console_url=console_url,
        )
    raise ValueError(
        f"Unsupported channel {channel!r}. Expected one of: {', '.join(SUPPORTED_CHATOPS_CHANNELS)}"
    )


def _is_safe_webhook_url_fallback(url: str) -> bool:
    """Pure-Python SSRF guard mirroring webhook_dispatcher._is_safe_webhook_url."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ('https', 'http') or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if (
        host in ('localhost', 'metadata.google.internal', '169.254.169.254')
        or host.endswith(('.local', '.internal', '.localhost'))
    ):
        return False
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return not (
            literal.is_private
            or literal.is_loopback
            or literal.is_link_local
            or literal.is_multicast
            or literal.is_reserved
            or literal.is_unspecified
        )
    try:
        infos = socket.getaddrinfo(
            host,
            parsed.port or (443 if parsed.scheme == 'https' else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror:
        return True
    except OSError:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


def _validate_webhook_url(url: str) -> bool:
    """Validate webhook URL using the repo's SSRF guard (with pure-Python fallback)."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        from zentinelle.services.webhook_dispatcher import _is_safe_webhook_url
    except Exception:
        return _is_safe_webhook_url_fallback(url)
    return _is_safe_webhook_url(url)


def dispatch_approval_notification(
    channel: str,
    webhook_url: str,
    approval: dict,
    *,
    console_url: str = '',
    routing_key: str = '',
    timeout: float = 5.0,
) -> dict:
    """Validate webhook_url against SSRF, format payload, and POST via httpx.

    Fail-safe: catches network/HTTP errors and returns ``{"delivered": False, "error": ...}``
    instead of raising.
    """
    normalized = (channel or '').strip().lower()
    if normalized not in SUPPORTED_CHATOPS_CHANNELS:
        return {
            'delivered': False,
            'channel': normalized,
            'error': f"Unsupported channel {channel!r}",
        }

    if not _validate_webhook_url(webhook_url):
        logger.warning('Blocked unsafe approval ChatOps webhook URL for channel %s', normalized)
        return {
            'delivered': False,
            'channel': normalized,
            'error': 'Blocked unsafe webhook URL (SSRF protection)',
        }

    payload = build_chatops_approval_payload(
        normalized,
        approval,
        console_url=console_url,
        routing_key=routing_key,
    )

    try:
        resp = httpx.post(
            webhook_url,
            json=payload,
            timeout=timeout,
            follow_redirects=False,
        )
        delivered = 200 <= resp.status_code < 300
        result = {
            'delivered': delivered,
            'channel': normalized,
            'status_code': resp.status_code,
        }
        if not delivered:
            result['error'] = f'Webhook returned HTTP {resp.status_code}'
        return result
    except Exception as exc:
        logger.warning('Approval ChatOps delivery failed (%s): %s', normalized, exc)
        return {
            'delivered': False,
            'channel': normalized,
            'error': str(exc),
        }
