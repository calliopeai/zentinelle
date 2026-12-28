"""Multi-agent delegation token issuance endpoint (#581).

POST /api/zentinelle/v1/delegation/issue
"""
import fnmatch

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import (ZentinelleAPIKeyAuthentication,
                                 get_endpoint_from_request)
from zentinelle.utils.delegation_tokens import (DEFAULT_TTL_SECONDS,
                                                MAX_TTL_SECONDS, TRUST_LEVELS,
                                                DelegationTokenError,
                                                issue_delegation_token,
                                                verify_delegation_token)


def _tool_permitted(tool: str, allowed_patterns) -> bool:
    return any(
        tool == pattern or fnmatch.fnmatch(tool, pattern)
        for pattern in allowed_patterns
    )


class DelegationIssueView(APIView):
    """Mint an attenuated delegation token for a sub-agent.

    Authenticated with the parent agent's Zentinelle API key. Enforces
    strict attenuation: a parent cannot mint a token whose trust level,
    max depth, or allowed tools exceed its own authority (or its own
    incoming delegation token when chaining).
    """

    authentication_classes = [ZentinelleAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        endpoint = get_endpoint_from_request(request)
        data = request.data if isinstance(request.data, dict) else {}

        tenant_id = str(endpoint.tenant_id)
        parent_agent_id = endpoint.agent_id
        metadata = endpoint.metadata or {}

        endpoint_trust = metadata.get('trust_level', 'standard')
        if endpoint_trust not in TRUST_LEVELS:
            endpoint_trust = 'standard'

        raw_endpoint_max_depth = metadata.get('max_delegation_depth', 3)
        endpoint_max_depth = (
            raw_endpoint_max_depth
            if isinstance(raw_endpoint_max_depth, int) and not isinstance(raw_endpoint_max_depth, bool) and raw_endpoint_max_depth >= 0
            else 3
        )
        endpoint_allowed_tools = metadata.get('allowed_tools')
        if not isinstance(endpoint_allowed_tools, list):
            endpoint_allowed_tools = None

        child_agent_id = data.get('child_agent_id', '')
        if not isinstance(child_agent_id, str) or len(child_agent_id) > 128:
            return Response(
                {'error': 'child_agent_id must be a string up to 128 characters'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if child_agent_id and child_agent_id == parent_agent_id:
            return Response(
                {'error': 'Cannot delegate to self'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # If chaining from an incoming delegation token, verify and attenuate against it.
        incoming_token = data.get('parent_token') or data.get('delegation_token')
        if incoming_token:
            try:
                parent_claims = verify_delegation_token(
                    incoming_token,
                    expected_tenant_id=tenant_id,
                )
            except DelegationTokenError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)

            if parent_claims.get('child_agent_id') and parent_claims['child_agent_id'] != parent_agent_id:
                return Response(
                    {'error': 'Parent delegation token was not issued for this agent'},
                    status=status.HTTP_403_FORBIDDEN,
                )

            token_trust = parent_claims.get('parent_trust_level', 'standard')
            effective_parent_trust = TRUST_LEVELS[
                min(TRUST_LEVELS.index(endpoint_trust), TRUST_LEVELS.index(token_trust))
            ]
            effective_max_depth = min(endpoint_max_depth, parent_claims['max_depth'])
            delegation_depth = parent_claims['delegation_depth'] + 1
            delegation_chain = [
                *parent_claims.get('delegation_chain', []),
                parent_claims['parent_agent_id'],
            ]
            parent_allowed_tools = parent_claims.get('allowed_tools')
            if parent_allowed_tools is None:
                parent_allowed_tools = endpoint_allowed_tools
        else:
            effective_parent_trust = endpoint_trust
            effective_max_depth = endpoint_max_depth
            delegation_depth = 1
            delegation_chain = []
            parent_allowed_tools = endpoint_allowed_tools

        # Prevent circular delegation.
        if parent_agent_id in delegation_chain or (child_agent_id and child_agent_id in delegation_chain):
            return Response(
                {'error': 'Circular delegation detected'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate & attenuate trust level.
        requested_trust = data.get('trust_level') or data.get('parent_trust_level') or effective_parent_trust
        if not isinstance(requested_trust, str) or requested_trust not in TRUST_LEVELS:
            return Response(
                {'error': f"trust_level must be one of {', '.join(TRUST_LEVELS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if TRUST_LEVELS.index(requested_trust) > TRUST_LEVELS.index(effective_parent_trust):
            return Response(
                {
                    'error': (
                        f"Requested trust_level '{requested_trust}' exceeds parent "
                        f"trust level '{effective_parent_trust}'"
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate & attenuate max depth.
        requested_max_depth = data.get('max_depth', effective_max_depth)
        if isinstance(requested_max_depth, bool) or not isinstance(requested_max_depth, int) or requested_max_depth < 1:
            return Response(
                {'error': 'max_depth must be a positive integer'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if requested_max_depth > effective_max_depth:
            return Response(
                {
                    'error': (
                        f"Requested max_depth {requested_max_depth} exceeds parent "
                        f"max_depth {effective_max_depth}"
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if delegation_depth > requested_max_depth:
            return Response(
                {
                    'error': (
                        f"Delegation depth {delegation_depth} exceeds authorized "
                        f"max_depth {requested_max_depth}"
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate & attenuate allowed tools.
        requested_allowed_tools = data.get('allowed_tools')
        if requested_allowed_tools is not None:
            if (
                not isinstance(requested_allowed_tools, list)
                or len(requested_allowed_tools) > 200
                or not all(isinstance(t, str) and 0 < len(t) <= 128 for t in requested_allowed_tools)
            ):
                return Response(
                    {'error': 'allowed_tools must be a bounded list of non-empty strings'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if parent_allowed_tools is not None:
                disallowed = [
                    tool for tool in requested_allowed_tools
                    if not _tool_permitted(tool, parent_allowed_tools)
                ]
                if disallowed:
                    return Response(
                        {'error': f"Cannot expand allowed_tools beyond parent scope: {disallowed}"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
            containment = metadata.get('containment')
            if isinstance(containment, dict) and containment.get('active', True):
                denied = containment.get('denied_tools') or []
                if isinstance(denied, list) and denied:
                    blocked = [
                        tool for tool in requested_allowed_tools
                        if _tool_permitted(tool, denied)
                    ]
                    if blocked:
                        return Response(
                            {'error': f"Cannot delegate contained tools: {blocked}"},
                            status=status.HTTP_403_FORBIDDEN,
                        )
            effective_allowed_tools = list(requested_allowed_tools)
        else:
            effective_allowed_tools = list(parent_allowed_tools) if parent_allowed_tools is not None else None

        # Validate TTL.
        ttl_seconds = data.get('ttl_seconds', DEFAULT_TTL_SECONDS)
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, int)
            or not (1 <= ttl_seconds <= MAX_TTL_SECONDS)
        ):
            return Response(
                {'error': f'ttl_seconds must be an integer between 1 and {MAX_TTL_SECONDS}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token = issue_delegation_token(
            tenant_id=tenant_id,
            parent_agent_id=parent_agent_id,
            child_agent_id=child_agent_id,
            parent_trust_level=requested_trust,
            max_depth=requested_max_depth,
            delegation_chain=delegation_chain,
            allowed_tools=effective_allowed_tools,
            ttl_seconds=ttl_seconds,
            delegation_depth=delegation_depth,
        )

        return Response(
            {
                'delegation_token': token,
                'parent_agent_id': parent_agent_id,
                'child_agent_id': child_agent_id,
                'parent_trust_level': requested_trust,
                'delegation_depth': delegation_depth,
                'max_depth': requested_max_depth,
                'delegation_chain': delegation_chain,
                'allowed_tools': effective_allowed_tools,
                'expires_in_seconds': ttl_seconds,
            },
            status=status.HTTP_201_CREATED,
        )
