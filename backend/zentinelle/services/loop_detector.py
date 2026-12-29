"""Runaway agent loop detection and SIEM (CEF / NDJSON) export (#591).

Provides:
- Pure-Python deterministic runaway loop detection across 4 signals:
  1. ``identical_repeat``: repeated identical ``(tool, args)`` calls
  2. ``ping_pong_cycle``: alternating ``A -> B -> A -> B`` cycles
  3. ``error_streak``: consecutive errored tool calls
  4. ``velocity_burst``: call rate spike within any 60-second window
- Pure-Python CEF (Common Event Format) and NDJSON formatters with strict
  delimiter/newline escaping to prevent SIEM log injection.
- Tenant-scoped ``export_siem_events`` helper backed by ``Event``.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

_SEVERITY_MAP = {
    'debug': 1,
    'info': 2,
    'low': 3,
    'notice': 4,
    'medium': 5,
    'warn': 6,
    'warning': 6,
    'high': 8,
    'error': 8,
    'critical': 10,
    'fatal': 10,
}

_CATEGORY_SEVERITY = {
    'telemetry': 2,
    'audit': 5,
    'alert': 8,
}


def _canonical_call_hash(tool: str, args: Any) -> str:
    """Return a deterministic SHA-256 hex digest for ``(tool, args)``."""
    canonical = json.dumps(
        {'tool': tool, 'args': args},
        sort_keys=True,
        separators=(',', ':'),
        default=str,
    )
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _parse_timestamp(value: Any) -> float | None:
    """Parse an ISO-8601 string or epoch number into UTC epoch seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith('Z'):
            raw = raw[:-1] + '+00:00'
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def _is_error_call(call: dict[str, Any]) -> bool:
    status = str(call.get('status') or '').strip().lower()
    if status == 'error':
        return True
    return bool(call.get('error'))


def detect_runaway_loop(
    tool_calls: list[dict[str, Any]],
    *,
    max_repeats: int = 4,
    max_error_streak: int = 3,
    max_ping_pong_cycles: int = 3,
    max_calls_per_minute: int = 30,
) -> dict[str, Any]:
    """Deterministically inspect a sequence of agent tool calls for runaway loops.

    Each entry in ``tool_calls`` is a dict with:
    - ``tool`` (str): tool name
    - ``args`` (any, optional): tool arguments
    - ``status`` (str, optional): ``"ok"`` or ``"error"``
    - ``timestamp`` (str | float | int, optional): ISO-8601 or epoch seconds

    Returns a dict with ``is_loop``, ``recommended_action``, ``signals``, and
    ``total_calls``.
    """
    calls = list(tool_calls or [])
    total_calls = len(calls)
    if total_calls == 0:
        return {
            'is_loop': False,
            'recommended_action': 'none',
            'signals': [],
            'total_calls': 0,
        }

    signatures: list[tuple[str, str]] = []
    timestamps: list[float] = []
    for item in calls:
        tool = str(item.get('tool') or '')
        args = item.get('args')
        sig_hash = _canonical_call_hash(tool, args)
        signatures.append((tool, sig_hash))
        ts = _parse_timestamp(item.get('timestamp'))
        if ts is not None:
            timestamps.append(ts)

    signals: list[dict[str, Any]] = []
    escalate_stop = False

    # 1. identical_repeat: consecutive OR sliding-window count >= max_repeats
    best_repeat_count = 0
    best_repeat_sig: tuple[str, str] | None = None

    consec_count = 0
    prev_sig: tuple[str, str] | None = None
    for sig in signatures:
        if sig == prev_sig:
            consec_count += 1
        else:
            prev_sig = sig
            consec_count = 1
        if consec_count > best_repeat_count:
            best_repeat_count = consec_count
            best_repeat_sig = sig

    window_size = max(max_repeats * 4, 20)
    window_counts: Counter[tuple[str, str]] = Counter()
    for idx, sig in enumerate(signatures):
        window_counts[sig] += 1
        if idx >= window_size:
            expired = signatures[idx - window_size]
            window_counts[expired] -= 1
            if window_counts[expired] <= 0:
                del window_counts[expired]
        if window_counts[sig] > best_repeat_count:
            best_repeat_count = window_counts[sig]
            best_repeat_sig = sig

    if best_repeat_sig is not None and best_repeat_count >= max_repeats:
        tool_name, sig_hash = best_repeat_sig
        signals.append({
            'type': 'identical_repeat',
            'tool': tool_name,
            'call_hash': sig_hash,
            'count': best_repeat_count,
            'threshold': max_repeats,
            'detail': (
                f"Tool '{tool_name}' invoked {best_repeat_count} times with "
                f"identical arguments (threshold {max_repeats})."
            ),
        })
        if best_repeat_count >= max_repeats * 2:
            escalate_stop = True

    # 2. ping_pong_cycle: alternating A -> B -> A -> B (A != B)
    best_cycles = 0
    best_pair: tuple[str, str] | None = None
    n = len(signatures)
    for i in range(n - 1):
        sig_a = signatures[i]
        sig_b = signatures[i + 1]
        if sig_a == sig_b:
            continue
        cycles = 1
        j = i + 2
        while j + 1 < n and signatures[j] == sig_a and signatures[j + 1] == sig_b:
            cycles += 1
            j += 2
        if cycles > best_cycles:
            best_cycles = cycles
            best_pair = (sig_a[0], sig_b[0])

    if best_pair is not None and best_cycles >= max_ping_pong_cycles:
        signals.append({
            'type': 'ping_pong_cycle',
            'tools': [best_pair[0], best_pair[1]],
            'cycles': best_cycles,
            'threshold': max_ping_pong_cycles,
            'detail': (
                f"Alternating cycle between '{best_pair[0]}' and '{best_pair[1]}' "
                f"repeated {best_cycles} times (threshold {max_ping_pong_cycles})."
            ),
        })
        if best_cycles >= max_ping_pong_cycles * 2:
            escalate_stop = True

    # 3. error_streak: >= max_error_streak consecutive errored calls
    max_streak = 0
    cur_streak = 0
    for item in calls:
        if _is_error_call(item):
            cur_streak += 1
            if cur_streak > max_streak:
                max_streak = cur_streak
        else:
            cur_streak = 0

    if max_streak >= max_error_streak:
        signals.append({
            'type': 'error_streak',
            'streak': max_streak,
            'threshold': max_error_streak,
            'detail': (
                f'{max_streak} consecutive tool call errors '
                f'(threshold {max_error_streak}).'
            ),
        })

    # 4. velocity_burst: >= max_calls_per_minute within any 60-second window
    if len(timestamps) >= max_calls_per_minute:
        timestamps.sort()
        max_in_window = 0
        left = 0
        for right, ts_right in enumerate(timestamps):
            while ts_right - timestamps[left] > 60.0:
                left += 1
            count_in_window = right - left + 1
            if count_in_window > max_in_window:
                max_in_window = count_in_window
        if max_in_window >= max_calls_per_minute:
            signals.append({
                'type': 'velocity_burst',
                'calls_in_window': max_in_window,
                'window_seconds': 60,
                'threshold': max_calls_per_minute,
                'detail': (
                    f'{max_in_window} tool calls within a 60s window '
                    f'(threshold {max_calls_per_minute}).'
                ),
            })

    if not signals:
        action = 'none'
    elif len(signals) >= 2 or escalate_stop:
        action = 'stop'
    else:
        action = 'contain'

    return {
        'is_loop': bool(signals),
        'recommended_action': action,
        'signals': signals,
        'total_calls': total_calls,
    }


# ---------------------------------------------------------------------------
# SIEM export helpers (CEF & NDJSON)
# ---------------------------------------------------------------------------


def escape_cef_header(value: Any) -> str:
    """Strictly escape CEF header delimiters (``\\``, ``|``, ``=``, ``\\r``, ``\\n``)."""
    text = '' if value is None else str(value)
    return (
        text
        .replace('\\', '\\\\')
        .replace('|', '\\|')
        .replace('=', '\\=')
        .replace('\r', '\\r')
        .replace('\n', '\\n')
    )


def escape_cef_extension(value: Any) -> str:
    """Strictly escape CEF extension delimiters (``\\``, ``|``, ``=``, ``\\r``, ``\\n``)."""
    text = '' if value is None else str(value)
    return (
        text
        .replace('\\', '\\\\')
        .replace('|', '\\|')
        .replace('=', '\\=')
        .replace('\r', '\\r')
        .replace('\n', '\\n')
    )


def _resolve_cef_severity(event_dict: dict[str, Any]) -> int:
    raw = event_dict.get('severity')
    if isinstance(raw, int) and not isinstance(raw, bool):
        return max(0, min(10, raw))
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key.isdigit():
            return max(0, min(10, int(key)))
        if key in _SEVERITY_MAP:
            return _SEVERITY_MAP[key]
    category = str(event_dict.get('event_category') or '').strip().lower()
    return _CATEGORY_SEVERITY.get(category, 5)


def format_event_cef(event_dict: dict[str, Any]) -> str:
    """Format an event dictionary as a single-line CEF v0 record."""
    event_type = escape_cef_header(event_dict.get('event_type') or 'unknown')
    name = escape_cef_header(
        event_dict.get('name') or event_dict.get('event_type') or 'Zentinelle Event'
    )
    severity = _resolve_cef_severity(event_dict)

    ext_pairs: list[str] = []
    field_map = (
        ('externalId', event_dict.get('id')),
        ('rt', event_dict.get('occurred_at')),
        ('cat', event_dict.get('event_category')),
        ('suser', event_dict.get('user_identifier')),
        ('tenantId', event_dict.get('tenant_id')),
        ('outcome', event_dict.get('status')),
        ('cs1', event_dict.get('correlation_id')),
    )
    for key, val in field_map:
        if val is not None and val != '':
            ext_pairs.append(f'{key}={escape_cef_extension(val)}')

    payload = event_dict.get('payload')
    if payload:
        msg_raw = (
            json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str)
            if isinstance(payload, (dict, list))
            else str(payload)
        )
        if len(msg_raw) > 512:
            msg_raw = msg_raw[:512]
        ext_pairs.append(f'msg={escape_cef_extension(msg_raw)}')

    extensions = ' '.join(ext_pairs)
    return f'CEF:0|CalliopeAI|Zentinelle|1.0|{event_type}|{name}|{severity}|{extensions}'


def format_event_ndjson(event_dict: dict[str, Any]) -> str:
    """Format an event dictionary as a single-line NDJSON record."""
    return json.dumps(event_dict, default=str, separators=(',', ':'))


def _serialize_event(event: Any) -> dict[str, Any]:
    return {
        'id': str(event.id),
        'tenant_id': event.tenant_id,
        'event_type': event.event_type,
        'event_category': event.event_category,
        'status': event.status,
        'user_identifier': event.user_identifier,
        'correlation_id': event.correlation_id,
        'endpoint_id': str(event.endpoint_id) if event.endpoint_id else '',
        'occurred_at': event.occurred_at.isoformat() if event.occurred_at else '',
        'received_at': event.received_at.isoformat() if event.received_at else '',
        'payload': event.payload if isinstance(event.payload, dict) else {},
    }


def export_siem_events(
    tenant_id: str,
    *,
    fmt: str = 'ndjson',
    window_hours: int = 24,
    limit: int = 1000,
) -> tuple[str, int]:
    """Export tenant-scoped ``Event`` rows in ``ndjson`` or ``cef`` format.

    Returns ``(serialized_body, event_count)``.
    """
    if not tenant_id:
        raise ValueError('tenant_id is required for SIEM export')

    fmt_norm = (fmt or 'ndjson').strip().lower()
    if fmt_norm not in ('ndjson', 'cef'):
        raise ValueError(f"Unsupported SIEM format {fmt!r}. Choose 'ndjson' or 'cef'.")

    from django.utils import timezone as dj_timezone

    from zentinelle.models import Event

    cutoff = dj_timezone.now() - timedelta(hours=window_hours)
    queryset = (
        Event.objects
        .filter(tenant_id=str(tenant_id), occurred_at__gte=cutoff)
        .order_by('-occurred_at')[:limit]
    )

    formatter = format_event_cef if fmt_norm == 'cef' else format_event_ndjson
    lines = [formatter(_serialize_event(ev)) for ev in queryset]
    body = ('\n'.join(lines) + '\n') if lines else ''
    return body, len(lines)
