"""Reversible PII Pseudonymization API endpoints (#582).

POST /api/zentinelle/v1/pseudonymize
POST /api/zentinelle/v1/pseudonymize/restore
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleAPIKeyAuthentication
from zentinelle.services.pseudonymizer import pseudonymize, restore


class PseudonymizeView(APIView):
    """POST /api/zentinelle/v1/pseudonymize"""

    authentication_classes = [ZentinelleAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        text = data.get('text')
        if not isinstance(text, str):
            return Response(
                {'error': 'text is required and must be a string'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session_id = data.get('session_id')
        if session_id is None:
            session_id = 'default'
        elif not isinstance(session_id, str):
            return Response(
                {'error': 'session_id must be a string'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        redacted_text, token_map = pseudonymize(text, session_id=session_id)
        redactions_count = sum(redacted_text.count(token) for token in token_map)

        return Response({
            'text': redacted_text,
            'redactions_count': redactions_count,
            'token_map': token_map,
        })


class PseudonymizeRestoreView(APIView):
    """POST /api/zentinelle/v1/pseudonymize/restore"""

    authentication_classes = [ZentinelleAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        text = data.get('text')
        if not isinstance(text, str):
            return Response(
                {'error': 'text is required and must be a string'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token_map = data.get('token_map')
        if not isinstance(token_map, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in token_map.items()
        ):
            return Response(
                {'error': 'token_map is required and must be a string-to-string mapping'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({'text': restore(text, token_map)})
