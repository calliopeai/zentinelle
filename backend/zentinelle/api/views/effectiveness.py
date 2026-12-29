"""Agent Effectiveness & Functional Assertion API endpoints.

GET  /api/zentinelle/v1/effectiveness
GET  /api/zentinelle/v1/agent/<agent_id>/effectiveness
POST /api/zentinelle/v1/effectiveness/assert
"""
import uuid

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import (ZentinelleAPIKeyAuthentication,
                                 ZentinelleServiceKeyAuthentication,
                                 get_endpoint_from_request)
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.models import Event
from zentinelle.services.effectiveness import (compute_effectiveness,
                                               evaluate_contract)


class _EffectivenessReadAccess(PortalAccess):
    """Allow portal users (including viewers) and service keys to read scorecards."""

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


class FleetEffectivenessView(APIView):
    """GET /api/zentinelle/v1/effectiveness"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_EffectivenessReadAccess]

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)
        try:
            window_hours = int(request.query_params.get('window_hours', 24))
        except (TypeError, ValueError):
            return Response({'error': 'window_hours must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        agent_id = request.query_params.get('agent_id') or None
        result = compute_effectiveness(tenant_id, agent_id=agent_id, window_hours=window_hours)
        if result is None:
            return Response({'error': f'Agent "{agent_id}" not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(result)


class AgentEffectivenessView(APIView):
    """GET /api/zentinelle/v1/agent/<agent_id>/effectiveness"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_EffectivenessReadAccess]

    def get(self, request, agent_id: str):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response({'error': 'Tenant context required'}, status=status.HTTP_403_FORBIDDEN)
        try:
            window_hours = int(request.query_params.get('window_hours', 24))
        except (TypeError, ValueError):
            return Response({'error': 'window_hours must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        result = compute_effectiveness(tenant_id, agent_id=agent_id, window_hours=window_hours)
        if result is None:
            return Response({'error': f'Agent "{agent_id}" not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(result)


class FunctionalAssertionView(APIView):
    """POST /api/zentinelle/v1/effectiveness/assert

    Records a task_outcome event and evaluates deterministic functional
    assertions (expected_status, max_turns, max_cost_usd, must_call_tools,
    must_not_error, required_artifacts) in real time.
    """

    authentication_classes = [ZentinelleAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        endpoint = get_endpoint_from_request(request)
        if endpoint is None:
            return Response({'error': 'Agent endpoint authentication required'}, status=status.HTTP_403_FORBIDDEN)

        data = request.data if isinstance(request.data, dict) else {}
        task_status = str(data.get('status') or '').strip().lower()
        if not task_status:
            return Response({'error': 'status is required (e.g. completed, failed, abandoned)'},
                            status=status.HTTP_400_BAD_REQUEST)

        contract = data.get('contract') or {}
        if not isinstance(contract, dict):
            return Response({'error': 'contract must be an object'}, status=status.HTTP_400_BAD_REQUEST)

        assertion_results = evaluate_contract(data, contract)
        correlation_id = str(data.get('task_id') or data.get('session_id') or uuid.uuid4())
        payload = {
            'status': task_status,
            'task_id': data.get('task_id', ''),
            'session_id': data.get('session_id', ''),
            'turns': data.get('turns'),
            'cost_usd': data.get('cost_usd'),
            'tools_called': data.get('tools_called') or [],
            'errors': data.get('errors') or [],
            'artifacts': data.get('artifacts') or [],
            'contract': contract,
            'assertion_results': assertion_results,
        }

        event = Event.objects.create(
            tenant_id=endpoint.tenant_id,
            endpoint=endpoint,
            event_type='task_outcome',
            event_category=Event.Category.TELEMETRY,
            correlation_id=correlation_id[:255],
            user_identifier=str(data.get('user_id') or '')[:255],
            payload=payload,
            occurred_at=timezone.now(),
        )

        return Response({
            'event_id': str(event.id),
            'agent_id': endpoint.agent_id,
            'status': task_status,
            'passed': assertion_results['all_passed'],
            'assertions': assertion_results,
        }, status=status.HTTP_201_CREATED)
