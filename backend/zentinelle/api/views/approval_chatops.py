"""Enterprise Approval Workflows ChatOps Preview & Quorum Evaluation API (#586).

POST /api/zentinelle/v1/approvals/chatops/preview
POST /api/zentinelle/v1/approvals/quorum/evaluate
"""
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.approval_chatops import (
    SUPPORTED_CHATOPS_CHANNELS, build_chatops_approval_payload,
    evaluate_approval_quorum)


class _ApprovalChatOpsReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and active service keys."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        from zentinelle.api.auth import ZentinelleServiceUser
        if isinstance(user, ZentinelleServiceUser):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_view
        return can_view(user)


class ApprovalChatOpsPreviewView(APIView):
    """POST /api/zentinelle/v1/approvals/chatops/preview"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_ApprovalChatOpsReadAccess]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        channel = data.get('channel')
        if not isinstance(channel, str) or channel.strip().lower() not in SUPPORTED_CHATOPS_CHANNELS:
            return Response(
                {
                    'error': (
                        f"Unsupported channel {channel!r}. "
                        f"Choose one of: {', '.join(SUPPORTED_CHATOPS_CHANNELS)}."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        normalized_channel = channel.strip().lower()

        approval = data.get('approval', {})
        if not isinstance(approval, dict):
            return Response(
                {'error': 'approval must be a JSON object'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        console_url = data.get('console_url', '')
        if not isinstance(console_url, str):
            return Response(
                {'error': 'console_url must be a string'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        routing_key = data.get('routing_key', '')
        if not isinstance(routing_key, str):
            return Response(
                {'error': 'routing_key must be a string'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payload = build_chatops_approval_payload(
            normalized_channel,
            approval,
            console_url=console_url,
            routing_key=routing_key,
        )
        return Response({'channel': normalized_channel, 'payload': payload})


class ApprovalQuorumEvaluateView(APIView):
    """POST /api/zentinelle/v1/approvals/quorum/evaluate"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_ApprovalChatOpsReadAccess]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        decisions = data.get('decisions', [])
        if not isinstance(decisions, list) or not all(isinstance(d, dict) for d in decisions):
            return Response(
                {'error': 'decisions must be a list of objects'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_quorum = data.get('required_quorum', 1)
        if isinstance(raw_quorum, bool):
            return Response(
                {'error': 'required_quorum must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            required_quorum = int(raw_quorum)
        except (TypeError, ValueError):
            return Response(
                {'error': 'required_quorum must be an integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        deny_overrides = data.get('deny_overrides', True)
        if not isinstance(deny_overrides, bool):
            return Response(
                {'error': 'deny_overrides must be a boolean'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        allow_self_approve = data.get('allow_self_approve', False)
        if not isinstance(allow_self_approve, bool):
            return Response(
                {'error': 'allow_self_approve must be a boolean'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requester_id = data.get('requester_id')
        if requester_id is not None and not isinstance(requester_id, str):
            return Response(
                {'error': 'requester_id must be a string or null'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        expires_at = data.get('expires_at')
        if expires_at is not None and not isinstance(expires_at, str):
            return Response(
                {'error': 'expires_at must be an ISO-8601 string or null'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = evaluate_approval_quorum(
                decisions,
                required_quorum=required_quorum,
                deny_overrides=deny_overrides,
                requester_id=requester_id,
                allow_self_approve=allow_self_approve,
                expires_at=expires_at,
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result)
