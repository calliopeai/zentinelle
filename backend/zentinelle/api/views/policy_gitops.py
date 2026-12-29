"""Policy-as-Code GitOps Manifest Export, Diff, Apply & Shadow Simulator API (#589).

GET  /api/zentinelle/v1/policies/manifest?format=json|yaml
POST /api/zentinelle/v1/policies/manifest/diff
POST /api/zentinelle/v1/policies/manifest/apply
POST /api/zentinelle/v1/policies/manifest/simulate
"""
from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from zentinelle.api.auth import ZentinelleServiceKeyAuthentication
from zentinelle.api.permissions import PORTAL_AUTH, PortalAccess
from zentinelle.auth.mode import is_open_mode
from zentinelle.services.policy_gitops import (PolicyManifestError,
                                               apply_tenant_manifest,
                                               diff_tenant_manifest,
                                               export_tenant_manifest,
                                               parse_manifest_text,
                                               render_manifest_yaml,
                                               simulate_policy_manifest)


class _PolicyGitOpsReadAccess(PortalAccess):
    """Allow all portal roles (including viewers) and service keys to read/diff/simulate."""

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


class _PolicyGitOpsWriteAccess(PortalAccess):
    """Allow only operators/admins and service keys to apply policy manifests."""

    def has_permission(self, request, view):
        if is_open_mode():
            return True
        user = getattr(request, 'user', None)
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        from zentinelle.api.auth import ZentinelleServiceUser
        if isinstance(user, ZentinelleServiceUser):
            return bool(user.is_active)
        from zentinelle.auth.roles import can_mutate
        return can_mutate(user)


def _resolve_tenant_id(request):
    tenant_id = getattr(request.user, 'tenant_id', None)
    if not tenant_id:
        from zentinelle.schema.auth_helpers import get_request_tenant_id
        tenant_id = get_request_tenant_id(request.user)
    if not tenant_id and is_open_mode():
        tenant_id = '00000000-0000-0000-0000-000000000001'
    return tenant_id


def _parse_bool_flag(value, default: bool, name: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ('1', 'true', 'yes'):
            return True
        if lowered in ('0', 'false', 'no'):
            return False
    raise PolicyManifestError(f'"{name}" must be a boolean.')


def _extract_manifest_from_request(request):
    content_type = (request.content_type or '').split(';')[0].strip().lower()
    if content_type in ('application/x-yaml', 'text/yaml', 'application/yaml', 'text/plain'):
        raw_text = request.body.decode('utf-8') if isinstance(request.body, (bytes, bytearray)) else str(request.body)
        return parse_manifest_text(raw_text)

    data = request.data
    if isinstance(data, str):
        return parse_manifest_text(data)
    if not isinstance(data, dict):
        raise PolicyManifestError('Request body must be a JSON object or YAML manifest.')

    if 'manifest_yaml' in data:
        return parse_manifest_text(data['manifest_yaml'])
    if 'manifest' in data:
        manifest = data['manifest']
        if isinstance(manifest, str):
            return parse_manifest_text(manifest)
        return manifest
    if 'policies' in data:
        return data

    raise PolicyManifestError(
        'Request body must provide "manifest", "manifest_yaml", or "policies".'
    )


class PolicyManifestView(APIView):
    """GET /api/zentinelle/v1/policies/manifest?format=json|yaml"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_PolicyGitOpsReadAccess]

    # Bypass DRF ?format= content negotiation so ?format=yaml does not 404.
    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer
        return (JSONRenderer(), JSONRenderer.media_type)

    def get(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        fmt = (request.GET.get('format') or 'json').strip().lower()
        if fmt not in ('json', 'yaml'):
            return Response(
                {'error': f"Unsupported format {fmt!r}. Choose 'json' or 'yaml'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        manifest = export_tenant_manifest(str(tenant_id))

        if fmt == 'yaml':
            yaml_body = render_manifest_yaml(manifest)
            response = HttpResponse(
                yaml_body,
                content_type='application/x-yaml; charset=utf-8',
            )
            response['Content-Disposition'] = 'attachment; filename="zentinelle-policies.yaml"'
            return response

        return Response(manifest, status=status.HTTP_200_OK)


class PolicyManifestDiffView(APIView):
    """POST /api/zentinelle/v1/policies/manifest/diff"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_PolicyGitOpsReadAccess]

    def post(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            manifest = _extract_manifest_from_request(request)
            diff = diff_tenant_manifest(str(tenant_id), manifest)
        except PolicyManifestError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'tenant_id': str(tenant_id),
                'diff': diff,
            },
            status=status.HTTP_200_OK,
        )


class PolicyManifestApplyView(APIView):
    """POST /api/zentinelle/v1/policies/manifest/apply"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_PolicyGitOpsWriteAccess]

    def post(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data if isinstance(request.data, dict) else {}
        try:
            manifest = _extract_manifest_from_request(request)
            raw_dry_run = data.get('dry_run', request.GET.get('dry_run'))
            raw_prune = data.get('prune', request.GET.get('prune'))
            dry_run = _parse_bool_flag(raw_dry_run, True, 'dry_run')
            prune = _parse_bool_flag(raw_prune, False, 'prune')
            actor = str(
                getattr(request.user, 'username', '')
                or getattr(request.user, 'pk', '')
                or 'gitops'
            )
            result = apply_tenant_manifest(
                str(tenant_id),
                manifest,
                dry_run=dry_run,
                prune=prune,
                actor=actor,
            )
        except PolicyManifestError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result, status=status.HTTP_200_OK)


class PolicyManifestSimulateView(APIView):
    """POST /api/zentinelle/v1/policies/manifest/simulate"""

    authentication_classes = [*PORTAL_AUTH, ZentinelleServiceKeyAuthentication]
    permission_classes = [_PolicyGitOpsReadAccess]

    def post(self, request):
        tenant_id = _resolve_tenant_id(request)
        if not tenant_id:
            return Response(
                {'error': 'Tenant context required'},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data if isinstance(request.data, dict) else {}
        try:
            manifest = _extract_manifest_from_request(request)
            scenarios = data.get('scenarios')
            if scenarios is None:
                raise PolicyManifestError('"scenarios" is required.')
            result = simulate_policy_manifest(str(tenant_id), manifest, scenarios)
        except PolicyManifestError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result, status=status.HTTP_200_OK)
