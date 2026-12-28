"""Trace Tree API endpoints for OTLP span observability (#574).

GET /api/zentinelle/v1/traces
GET /api/zentinelle/v1/traces/<trace_id>
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.models import Event

_MODEL_ATTR_KEYS = (
    'gen_ai.request.model',
    'gen_ai.response.model',
    'llm.model_name',
)

_MAX_WINDOW_HOURS = 24 * 90
_MAX_LIMIT = 200
_MAX_SCAN_EVENTS = 10000


class _TracesReadAccess(PortalAccess):
    """Allow portal users (including viewers) and service keys to read traces."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        return bool(request.user and request.user.is_authenticated)


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


def _extract_session_id(payload):
    if not isinstance(payload, dict):
        return ''
    context = payload.get('context')
    if isinstance(context, dict) and context.get('session_id'):
        return str(context['session_id'])
    return str(payload.get('session_id') or '')


def _extract_span_name(payload):
    if not isinstance(payload, dict):
        return ''
    if payload.get('span_name'):
        return str(payload['span_name'])
    content = payload.get('content')
    if isinstance(content, dict) and content.get('name'):
        return str(content['name'])
    return ''


def _extract_duration_ms(payload):
    if not isinstance(payload, dict):
        return 0.0
    try:
        value = float(payload.get('duration_ms') or 0.0)
        return max(0.0, value)
    except (TypeError, ValueError):
        return 0.0


def _extract_telemetry_attributes(payload):
    if not isinstance(payload, dict):
        return {}
    attrs = payload.get('telemetry_attributes')
    return attrs if isinstance(attrs, dict) else {}


def _is_error_span(payload):
    if not isinstance(payload, dict):
        return False
    span_status = payload.get('status', 0)
    if span_status == 2:
        return True
    if isinstance(span_status, str) and span_status.strip().lower() in ('2', 'error', 'status_code_error'):
        return True
    attrs = _extract_telemetry_attributes(payload)
    return bool(attrs.get('error.type'))


def _summarize_trace(trace_id, events):
    ordered = sorted(events, key=lambda e: e.occurred_at)
    min_start = ordered[0].occurred_at

    span_ids = {
        str(e.payload.get('span_id') or '')
        for e in ordered
        if isinstance(e.payload, dict) and e.payload.get('span_id')
    }

    root_span_name = ''
    session_id = ''
    agent_id = ''
    has_errors = False
    models = set()
    max_end_offset_ms = 0.0

    for event in ordered:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if not session_id:
            session_id = _extract_session_id(payload)
        if not agent_id:
            if event.endpoint_id and getattr(event, 'endpoint', None) is not None:
                agent_id = event.endpoint.agent_id
            elif payload.get('agent_id'):
                agent_id = str(payload['agent_id'])

        parent_span_id = str(payload.get('parent_span_id') or '')
        if not root_span_name and (not parent_span_id or parent_span_id not in span_ids):
            root_span_name = _extract_span_name(payload)

        if _is_error_span(payload):
            has_errors = True

        attrs = _extract_telemetry_attributes(payload)
        for key in _MODEL_ATTR_KEYS:
            val = attrs.get(key)
            if val:
                models.add(str(val))

        offset_ms = (event.occurred_at - min_start).total_seconds() * 1000.0
        end_offset_ms = offset_ms + _extract_duration_ms(payload)
        if end_offset_ms > max_end_offset_ms:
            max_end_offset_ms = end_offset_ms

    if not root_span_name:
        root_span_name = _extract_span_name(ordered[0].payload) or 'unknown'

    return {
        'trace_id': trace_id,
        'session_id': session_id,
        'agent_id': agent_id,
        'root_span_name': root_span_name,
        'span_count': len(ordered),
        'total_duration_ms': round(max_end_offset_ms, 2),
        'has_errors': has_errors,
        'started_at': min_start.isoformat(),
        'models': sorted(models),
    }


class TraceListView(APIView):
    """GET /api/zentinelle/v1/traces"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_TracesReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)

        try:
            window_hours = int(request.query_params.get('window_hours', 24))
        except (TypeError, ValueError):
            return Response({'error': 'window_hours must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        if window_hours < 1 or window_hours > _MAX_WINDOW_HOURS:
            return Response(
                {'error': f'window_hours must be between 1 and {_MAX_WINDOW_HOURS}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            limit = int(request.query_params.get('limit', 50))
        except (TypeError, ValueError):
            return Response({'error': 'limit must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        if limit < 1 or limit > _MAX_LIMIT:
            return Response(
                {'error': f'limit must be between 1 and {_MAX_LIMIT}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        agent_id = (request.query_params.get('agent_id') or '').strip()
        session_id = (request.query_params.get('session_id') or '').strip()

        since = timezone.now() - timedelta(hours=window_hours)
        qs = (
            Event.objects.filter(
                tenant_id=tenant_id,
                event_type='agent_host.span',
                occurred_at__gte=since,
            )
            .select_related('endpoint')
            .order_by('-occurred_at')
        )
        if agent_id:
            qs = qs.filter(endpoint__agent_id=agent_id)

        grouped = {}
        for event in qs[:_MAX_SCAN_EVENTS]:
            payload = event.payload if isinstance(event.payload, dict) else {}
            trace_id = str(payload.get('trace_id') or '').strip()
            if not trace_id:
                continue
            if session_id and _extract_session_id(payload) != session_id:
                continue
            grouped.setdefault(trace_id, []).append(event)

        traces = [_summarize_trace(tid, evs) for tid, evs in grouped.items()]
        traces.sort(key=lambda t: t['started_at'], reverse=True)
        return Response({'traces': traces[:limit]})


class TraceDetailView(APIView):
    """GET /api/zentinelle/v1/traces/<str:trace_id>"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_TracesReadAccess]

    def get(self, request, trace_id: str):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)

        events = list(
            Event.objects.filter(
                tenant_id=tenant_id,
                event_type='agent_host.span',
                payload__trace_id=trace_id,
            )
            .select_related('endpoint')
            .order_by('occurred_at')
        )
        if not events:
            return Response({'error': f'Trace "{trace_id}" not found'}, status=status.HTTP_404_NOT_FOUND)

        min_start = events[0].occurred_at
        session_id = ''
        agent_id = ''
        spans = []
        max_end_offset_ms = 0.0

        for event in events:
            payload = event.payload if isinstance(event.payload, dict) else {}
            if not session_id:
                session_id = _extract_session_id(payload)
            if not agent_id:
                if event.endpoint_id and getattr(event, 'endpoint', None) is not None:
                    agent_id = event.endpoint.agent_id
                elif payload.get('agent_id'):
                    agent_id = str(payload['agent_id'])

            duration_ms = _extract_duration_ms(payload)
            offset_ms = max(0.0, (event.occurred_at - min_start).total_seconds() * 1000.0)
            if offset_ms + duration_ms > max_end_offset_ms:
                max_end_offset_ms = offset_ms + duration_ms

            spans.append({
                'span_id': str(payload.get('span_id') or ''),
                'parent_span_id': str(payload.get('parent_span_id') or ''),
                'span_name': _extract_span_name(payload),
                'span_kind': payload.get('span_kind', 0),
                'duration_ms': round(duration_ms, 2),
                'status': payload.get('status', 0),
                'occurred_at': event.occurred_at.isoformat(),
                'offset_ms': round(offset_ms, 2),
                'telemetry_attributes': _extract_telemetry_attributes(payload),
            })

        return Response({
            'trace_id': trace_id,
            'session_id': session_id,
            'agent_id': agent_id,
            'total_duration_ms': round(max_end_offset_ms, 2),
            'span_count': len(spans),
            'spans': spans,
        })
