"""
LLM proxy — transparent HTTPS passthrough with policy enforcement.

Routes:
    /proxy/anthropic/*  → api.anthropic.com
    /proxy/openai/*     → api.openai.com
    /proxy/generic/*    → per-tenant configured base URL (future)

The agent sets its LLM SDK base_url to point here instead of the provider.
Authentication: agent's sk_agent_* key in X-Zentinelle-Key header.
The original provider API key passes through in the Authorization header.

Note: httpx is required (already used by ClientCoveTenantResolver).
"""
import json
import logging
import posixpath
import re
import uuid
from urllib.parse import urlparse

from django.http import JsonResponse, StreamingHttpResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from zentinelle.auth.resolver import StandaloneTenantResolver
from zentinelle.models import AgentEndpoint
from zentinelle.services.content_capture import record_interaction
from zentinelle.services.policy_engine import PolicyEngine
from zentinelle.services.provider_usage import parse_usage


def _extract_sse_text(content: bytes) -> str:
    """
    Extract concatenated assistant text from a buffered SSE stream.

    Handles both OpenAI and Anthropic streaming formats:
    - OpenAI: data: {"choices": [{"delta": {"content": "..."}}]}
    - Anthropic: data: {"delta": {"type": "text_delta", "text": "..."}}
    """
    text_parts = []
    try:
        text = content.decode('utf-8', errors='replace')
    except Exception:
        return ''

    for line in text.splitlines():
        if not line.startswith('data: '):
            continue
        data_str = line[6:].strip()
        if data_str == '[DONE]':
            break
        try:
            data = json.loads(data_str)
        except (ValueError, TypeError):
            continue

        # OpenAI streaming format
        for choice in data.get('choices', []):
            delta = choice.get('delta', {})
            chunk = delta.get('content') or delta.get('text') or ''
            if chunk:
                text_parts.append(chunk)

        # Anthropic streaming format
        delta = data.get('delta', {})
        if delta.get('type') == 'text_delta':
            chunk = delta.get('text') or ''
            if chunk:
                text_parts.append(chunk)

    return ''.join(text_parts)


def _gemini_model_from_path(path: str) -> str:
    """The model a Gemini or Vertex path names (.../models/gemini-2.5-pro:generateContent)."""
    _, sep, rest = ('/' + path).partition('/models/')
    if not sep:
        return ''
    for end in (':', '/'):
        rest = rest.split(end, 1)[0]
    return rest


logger = logging.getLogger(__name__)

MAX_RESPONSE_SIZE = 50 * 1024 * 1024  # 50 MB

PROVIDERS = {
    'anthropic': 'https://api.anthropic.com',
    'openai': 'https://api.openai.com/v1',
    'google': 'https://generativelanguage.googleapis.com',
    'openrouter': 'https://openrouter.ai/api/v1',
}

VERTEX_REGIONS = {
    'us-central1', 'us-east1', 'us-west1', 'europe-west1',
    'europe-west4', 'asia-northeast1', 'asia-southeast1',
}

# A Google Cloud project id. It is placed into the upstream path, which
# carries the provider key.
_VERTEX_PROJECT = re.compile(r'[a-z][a-z0-9-]{4,29}')

# The inference routes, relative to each provider's base URL. Only these are
# forwarded: everything else on a provider's API (files, batches, fine-tunes,
# vector stores, account endpoints) would run on the injected key, and policy
# only ever sees a request body.
_INFERENCE_PATHS = {
    'openai': re.compile(r'chat/completions|completions|responses|embeddings'),
    'anthropic': re.compile(r'v1/messages|v1/messages/count_tokens|v1/complete'),
    'google': re.compile(
        r'v1(beta)?/models/[A-Za-z0-9._-]+:(generateContent|streamGenerateContent|countTokens|embedContent|batchEmbedContents)'),
    'vertex': re.compile(
        r'publishers/[a-z0-9-]+/models/[A-Za-z0-9._@-]+:'
        r'(generateContent|streamGenerateContent|countTokens|rawPredict|streamRawPredict)'),
    'openrouter': re.compile(r'chat/completions|completions|embeddings'),
}


class _ProviderKeyUnreadable(Exception):
    """A tenant's stored provider key exists but cannot be decrypted."""


# Headers that must not be forwarded to the upstream provider.
_HOP_BY_HOP = frozenset([
    'connection',
    'keep-alive',
    'proxy-authenticate',
    'proxy-authorization',
    'te',
    'trailers',
    'transfer-encoding',
    'upgrade',
    'host',
    'x-zentinelle-key',
    # Strip reverse-proxy headers that shouldn't reach upstream providers
    'x-real-ip',
    'x-forwarded-for',
    'x-forwarded-proto',
    'x-forwarded-host',
])


def _estimate_input_tokens(messages) -> int:
    """Rough estimate of input token count from a messages list."""
    if not isinstance(messages, list):
        return 0
    total_chars = sum(
        len(m.get('content', '') if isinstance(m.get('content'), str) else '')
        for m in messages
    )
    # ~4 chars per token is a common rough estimate
    return max(1, total_chars // 4)


@method_decorator(csrf_exempt, name='dispatch')
class ProxyView(View):
    """
    Transparent HTTPS proxy for LLM provider APIs with policy enforcement.

    All LLM SDK traffic is forwarded verbatim after passing the policy engine.
    The only header stripped before forwarding is X-Zentinelle-Key.
    """

    def dispatch(self, request, provider: str, path: str):
        """Route and proxy an incoming request to the upstream LLM provider."""
        # 1. Validate Zentinelle agent key
        zentinelle_key = request.headers.get('X-Zentinelle-Key', '').strip()
        if not zentinelle_key:
            return JsonResponse(
                {'error': 'missing_key', 'detail': 'X-Zentinelle-Key header is required'},
                status=401,
            )

        resolver = StandaloneTenantResolver()
        auth = resolver._validate_agent_key(zentinelle_key)

        if not auth.valid:
            return JsonResponse(
                {'error': 'invalid_key', 'detail': auth.error or 'Invalid agent key'},
                status=401,
            )

        tenant_id = auth.tenant_id

        # 2. Validate provider
        supported = set(PROVIDERS.keys()) | {'vertex'}
        if provider not in supported:
            return JsonResponse(
                {'error': 'unsupported_provider', 'detail': f"Provider '{provider}' is not supported"},
                status=404,
            )

        # Gemini names the model in the path, and the policy check reads it
        # from there. httpx resolves dot segments before sending, so an
        # unresolved path could show policy one model (models/cheap/../expensive)
        # while the provider serves another; the resolved path is the one
        # checked against the inference routes, read and forwarded. On Vertex
        # a leading .. would also leave the project the URL is built for, and
        # a resolved path that is not a publisher model route is refused.
        if provider in ('google', 'vertex'):
            path = posixpath.normpath('/' + path).lstrip('/')
        if request.method != 'POST' or not _INFERENCE_PATHS[provider].fullmatch(path):
            return JsonResponse(
                {'error': 'path_not_allowed',
                 'detail': f"Only {provider} inference requests are proxied"},
                status=403,
            )

        # 3. Look up AgentEndpoint for policy evaluation
        agent_user_id = auth.user_id or ''
        endpoint = None
        if agent_user_id.startswith('agent:'):
            endpoint_id = agent_user_id[len('agent:'):]
            try:
                endpoint = AgentEndpoint.objects.get(id=endpoint_id, tenant_id=tenant_id)
            except AgentEndpoint.DoesNotExist:
                pass

        if endpoint is None:
            return JsonResponse(
                {'error': 'endpoint_not_found', 'detail': 'Agent key does not match any active endpoint'},
                status=403,
            )

        gemini_model = _gemini_model_from_path(path) if provider in ('google', 'vertex') else ''

        # 4. Build evaluation context from request body
        context = {
            'action': 'llm:invoke',
            'provider': provider,
            'path': path,
            'request_id': request.headers.get('X-Request-ID') or str(uuid.uuid4()),
        }
        if gemini_model:
            context['model'] = gemini_model
        # Give network_policy evaluators the actual upstream destination before
        # the request is sent. Without this, an allowlist could only enforce
        # allow_outbound and every provider domain would bypass domain rules.
        if provider == 'vertex':
            try:
                upstream_url = self._build_vertex_url(request, path)
            except ValueError as exc:
                return JsonResponse({'error': 'vertex_config_invalid', 'detail': str(exc)}, status=400)
            if not upstream_url:
                return JsonResponse(
                    {'error': 'vertex_config_missing',
                     'detail': 'Set X-Vertex-Region and X-Vertex-Project headers'},
                    status=400,
                )
            upstream_base = f'https://{urlparse(upstream_url).hostname}'
        else:
            upstream_base = PROVIDERS[provider]
            upstream_url = f"{upstream_base}/{path}"
        context['url'] = upstream_base
        context['domain'] = urlparse(upstream_base).hostname or ''

        body_bytes = b''
        if request.method in ('POST', 'PUT', 'PATCH'):
            body_bytes = request.body
            if body_bytes:
                try:
                    body_json = json.loads(body_bytes)
                    model = body_json.get('model', '')
                    if model and not gemini_model:
                        context['model'] = model
                    messages = body_json.get('messages', [])
                    if messages:
                        context['input_tokens'] = _estimate_input_tokens(messages)
                    safety_settings = body_json.get('safetySettings', body_json.get('safety_settings', []))
                    if safety_settings:
                        context['safety_settings'] = safety_settings

                    from zentinelle.services.multimodal_scanner import \
                        analyze_request_body
                    mm = analyze_request_body(body_json, provider)
                    if mm.has_media:
                        context['multimodal'] = mm.media_summary
                        context['has_multimodal'] = True
                    if mm.combined_text:
                        context['extracted_text'] = mm.combined_text[:5000]
                except (ValueError, TypeError):
                    pass

        context['_body_bytes'] = body_bytes

        # 5. Policy evaluation
        engine = PolicyEngine()
        eval_result = engine.evaluate(endpoint, 'llm:invoke', context=context)

        # Interaction logging happens after we have the upstream response

        if not eval_result.allowed:
            return JsonResponse(
                {
                    'error': 'policy_denied',
                    'detail': eval_result.reason or 'Request blocked by policy',
                },
                status=403,
            )

        # 6. Forward to upstream provider via httpx. The query string can carry
        # a provider key (Google's ?key=), so logs use the URL without it.
        log_url = upstream_url
        if request.META.get('QUERY_STRING'):
            upstream_url += '?' + request.META['QUERY_STRING']

        # Build forwarding headers — strip X-Zentinelle-Key and hop-by-hop headers
        forward_headers = {}
        for header, value in request.headers.items():
            if header.lower() not in _HOP_BY_HOP:
                forward_headers[header] = value
        for h in ('x-vertex-region', 'x-vertex-project'):
            forward_headers.pop(h, None)
            forward_headers.pop(h.title(), None)
        # Managed gateway mode: if tenant has a stored provider key, inject it
        try:
            managed_key = self._get_managed_provider_key(tenant_id, provider)
        except _ProviderKeyUnreadable:
            logger.error('Stored %s key for tenant %s cannot be decrypted', provider, tenant_id)
            return JsonResponse(
                {'error': 'provider_key_unreadable',
                 'detail': f'The stored {provider} key cannot be decrypted'},
                status=503,
            )
        if managed_key:
            # Drop the client's own credentials whatever their case: Django
            # gives 'X-Api-Key', and httpx would send it beside the injected
            # 'x-api-key', leaving the upstream to pick whose account pays.
            for header in [h for h in forward_headers
                           if h.lower() in ('authorization', 'x-api-key', 'x-goog-api-key')]:
                del forward_headers[header]
            if provider == 'anthropic':
                forward_headers['x-api-key'] = managed_key
            elif provider == 'google':
                forward_headers['x-goog-api-key'] = managed_key
            else:
                forward_headers['Authorization'] = f'Bearer {managed_key}'

        # Set correct Host (just the hostname, not the path)
        if provider in PROVIDERS:
            forward_headers['Host'] = urlparse(PROVIDERS[provider]).hostname
        else:
            forward_headers['Host'] = urlparse(upstream_url).hostname

        # Header names only: values include provider keys, the injected
        # managed key among them, and production logs at INFO.
        logger.info('Proxy %s %s → %s headers=%s', request.method, path, log_url, sorted(forward_headers))

        try:
            import httpx

            is_streaming = False
            if body_bytes:
                try:
                    bj = json.loads(body_bytes)
                    is_streaming = bool(bj.get('stream', False))
                except (ValueError, TypeError):
                    pass

            if is_streaming:
                # Buffer the full SSE response so OUTPUT_FILTER can scan before delivery.
                # This adds latency equal to the full generation time but ensures
                # output policy enforcement is real — not post-hoc.
                with httpx.Client(timeout=120.0) as client:
                    with client.stream(
                        request.method,
                        upstream_url,
                        headers=forward_headers,
                        content=body_bytes,
                    ) as upstream_response:
                        upstream_status = upstream_response.status_code
                        upstream_content_type = upstream_response.headers.get(
                            'content-type', 'text/event-stream'
                        )
                        buffered_chunks = []
                        buffered_size = 0
                        for chunk in upstream_response.iter_bytes():
                            buffered_size += len(chunk)
                            if buffered_size > MAX_RESPONSE_SIZE:
                                # The provider bills the call whether or not
                                # the caller gets the answer.
                                self._log_interaction(endpoint, provider, context, eval_result,
                                                      response_body=b''.join(buffered_chunks),
                                                      upstream_status=upstream_status)
                                return JsonResponse(
                                    {'error': 'response_too_large',
                                     'detail': f'Response exceeded {MAX_RESPONSE_SIZE} bytes limit'},
                                    status=502,
                                )
                            buffered_chunks.append(chunk)

                full_content = b''.join(buffered_chunks)

                # Check for OUTPUT_FILTER policies and scan buffered content
                from zentinelle.models import Policy as _Policy
                output_filter_policies = _Policy.objects.filter(
                    tenant_id=tenant_id,
                    policy_type=_Policy.PolicyType.OUTPUT_FILTER,
                    enabled=True,
                ).exists()

                if output_filter_policies and full_content:
                    output_text = full_content.decode("utf-8", errors="replace")
                    if output_text:
                        output_context = dict(context)
                        output_context['output_text'] = output_text
                        denied = None
                        try:
                            filter_result = engine.evaluate(
                                endpoint, 'llm:response', context=output_context
                            )
                            if not filter_result.allowed:
                                denied = JsonResponse(
                                    {
                                        'error': 'output_policy_denied',
                                        'detail': filter_result.reason or 'Response blocked by output filter',
                                    },
                                    status=403,
                                )
                        except Exception as exc:
                            logger.warning('Streaming output filter evaluation failed: %s', exc)
                            denied = JsonResponse({'error': 'output_inspection_failed'}, status=503)
                        if denied is not None:
                            # The provider bills a call whose answer is withheld.
                            self._log_interaction(endpoint, provider, context, eval_result,
                                                  response_body=full_content,
                                                  upstream_status=upstream_status)
                            return denied

                self._log_interaction(endpoint, provider, context, eval_result,
                                      response_body=full_content, upstream_status=upstream_status)

                def stream_generator():
                    for chunk in buffered_chunks:
                        yield chunk

                return StreamingHttpResponse(
                    stream_generator(),
                    status=upstream_status,
                    content_type=upstream_content_type,
                )
            else:
                with httpx.Client(timeout=120.0) as client:
                    upstream_response = client.request(
                        request.method,
                        upstream_url,
                        headers=forward_headers,
                        content=body_bytes,
                    )

                # 7. Optional: OUTPUT_FILTER scan on response body (non-streaming only)
                response_body = upstream_response.content
                from zentinelle.models import Policy as _Policy
                output_filter_policies = _Policy.objects.filter(
                    tenant_id=tenant_id,
                    policy_type=_Policy.PolicyType.OUTPUT_FILTER,
                    enabled=True,
                ).exists()

                if output_filter_policies and response_body:
                    denied = None
                    try:
                        out_text = response_body.decode('utf-8', errors='replace')
                        output_context = dict(context)
                        output_context['output_text'] = out_text
                        filter_result = engine.evaluate(endpoint, 'llm:response', context=output_context)
                        if not filter_result.allowed:
                            denied = JsonResponse(
                                {'error': 'output_policy_denied',
                                 'detail': filter_result.reason or 'Response blocked by output filter'},
                                status=403,
                            )
                    except Exception as exc:
                        logger.warning('Output filter evaluation failed: %s', exc)
                        denied = JsonResponse({'error': 'output_inspection_failed'}, status=503)
                    if denied is not None:
                        # The provider bills a call whose answer is withheld.
                        self._log_interaction(endpoint, provider, context, eval_result,
                                              response_body=response_body,
                                              upstream_status=upstream_response.status_code)
                        return denied

                self._log_interaction(endpoint, provider, context, eval_result,
                                      response_body=response_body,
                                      upstream_status=upstream_response.status_code)

                from django.http import HttpResponse
                django_response = HttpResponse(
                    response_body,
                    status=upstream_response.status_code,
                    content_type=upstream_response.headers.get(
                        'content-type', 'application/octet-stream'
                    ),
                )
                return django_response

        except httpx.ConnectError as exc:
            logger.error('Proxy connect error to %s: %s', log_url, exc)
            return JsonResponse(
                {'error': 'upstream_unreachable', 'detail': str(exc)},
                status=502,
            )
        except httpx.TimeoutException as exc:
            logger.error('Proxy timeout to %s: %s', log_url, exc)
            return JsonResponse(
                {'error': 'upstream_timeout', 'detail': str(exc)},
                status=504,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error('Proxy error forwarding to %s: %s', log_url, exc)
            return JsonResponse(
                {'error': 'proxy_error', 'detail': 'An internal proxy error occurred'},
                status=502,
            )

    @staticmethod
    def _get_managed_provider_key(tenant_id, provider):
        """The provider key to inject for this tenant, or None to forward the client's own.

        The tenant's stored LLMProviderKey first. The install's env keys are
        one account's keys, so, as on the gateway, they serve a tenant with no
        stored key only when ALLOW_ENV_PROVIDER_KEYS marks the install single
        tenant. A stored key that cannot be decrypted raises
        _ProviderKeyUnreadable rather than falling back: serving the tenant on
        another account's key is no recovery.
        """
        import os

        from django.conf import settings

        from zentinelle.models import LLMProviderKey

        record = LLMProviderKey.objects.filter(tenant_id=tenant_id, provider=provider, is_active=True).first()
        # A row without ciphertext is a keyless provider toggle, not a key.
        if record is not None and record.encrypted_key:
            key = record.get_key()
            if not key:
                raise _ProviderKeyUnreadable(provider)
            return key
        if not settings.ALLOW_ENV_PROVIDER_KEYS:
            return None
        # No vertex entry: GOOGLE_API_KEY is a Gemini API key, and Vertex
        # takes an OAuth token, so injecting it would only replace the
        # caller's working credential with one Vertex refuses.
        env_map = {
            'openai': 'OPENAI_API_KEY',
            'anthropic': 'ANTHROPIC_API_KEY',
            'google': 'GOOGLE_API_KEY',
            'openrouter': 'OPENROUTER_API_KEY',
        }
        env_var = env_map.get(provider)
        if not env_var:
            return None
        key = os.environ.get(f'MANAGED_{env_var}', '') or os.environ.get(env_var, '')
        return key if key else None

    @staticmethod
    def _build_vertex_url(request, path):
        """Build Vertex AI upstream URL from request headers.

        Returns None when the region or project is missing. Raises ValueError
        for a region or project that is not a real one: both go into the
        upstream URL, which receives the provider key.
        """
        region = (request.headers.get('X-Vertex-Region', '') or
                  request.META.get('HTTP_X_VERTEX_REGION', '')).strip()
        project = (request.headers.get('X-Vertex-Project', '') or
                   request.META.get('HTTP_X_VERTEX_PROJECT', '')).strip()

        if not region or not project:
            import os
            region = region or os.environ.get('VERTEX_REGION', '')
            project = project or os.environ.get('VERTEX_PROJECT', '')

        if not region or not project:
            return None

        if region not in VERTEX_REGIONS:
            raise ValueError('Unsupported Vertex AI region')
        if not _VERTEX_PROJECT.fullmatch(project):
            raise ValueError('Invalid Vertex AI project id')

        return f'https://{region}-aiplatform.googleapis.com/v1/projects/{project}/locations/{region}/{path}'

    def _log_interaction(self, endpoint, provider, context, eval_result,
                         response_body=None, upstream_status=None):
        """Log proxy request to InteractionLog and record usage metrics."""
        from django.utils import timezone

        from zentinelle.models.compliance import InteractionLog
        from zentinelle.services.usage_tracking import UsageTrackingService

        model = context.get('model', '')
        # Canonical counts: input_tokens is uncached input; the cache counts
        # are input the provider bills beside it.
        input_tokens = context.get('input_tokens', 0)
        output_tokens = 0
        cache_read_tokens = 0
        cache_write_tokens = 0
        output_content = ''
        latency_ms = None

        if response_body:
            parsed = self._parse_provider_response(provider, response_body)
            if parsed.get('usage_reported'):
                input_tokens = parsed['input_tokens']
                output_tokens = parsed['output_tokens']
                cache_read_tokens = parsed['cache_read_tokens']
                cache_write_tokens = parsed['cache_write_tokens']
            output_content = parsed.get('output_text', '')[:2000]
            latency_ms = parsed.get('latency_ms')
        billable_input = input_tokens + cache_read_tokens + cache_write_tokens
        total_tokens = billable_input + output_tokens

        cost = None
        if model and total_tokens > 0:
            in_cost, out_cost = UsageTrackingService.calculate_cost(model, billable_input, output_tokens, provider)
            # An unpriced model's cost stays unknown (None), never $0.
            cost = None if in_cost is None else float(in_cost + out_cost)

        body_bytes = context.get('_body_bytes', b'')
        input_preview = ''
        if body_bytes:
            try:
                body_json = json.loads(body_bytes)
                messages = body_json.get('messages', [])
                if messages:
                    last_msg = messages[-1]
                    content = last_msg.get('content', '')
                    input_preview = content[:2000] if isinstance(content, str) else json.dumps(content, default=str)[:2000]
                else:
                    input_preview = body_json.get('prompt', '')[:2000]
            except (ValueError, TypeError):
                pass
        if not input_preview:
            input_preview = f"{provider}/{context.get('path', '')}"

        user_identifier = context.get('user_id', '')

        try:
            record_interaction(
                tenant_id=endpoint.tenant_id,
                endpoint=endpoint,
                deployment_id_ext=endpoint.deployment_id_ext,
                user_identifier=user_identifier,
                session_id=context.get('session_id', ''),
                interaction_type=InteractionLog.InteractionType.CHAT,
                ai_provider=provider,
                ai_model=model or endpoint.agent_type,
                input_content=input_preview,
                input_token_count=billable_input or None,
                output_content=output_content or None,
                output_token_count=output_tokens or None,
                total_tokens=total_tokens or None,
                estimated_cost_usd=cost,
                latency_ms=latency_ms,
                classification='model_request',
                topics=[provider, model] if model else [provider],
                tool_calls=[],
                occurred_at=timezone.now(),
            )
        except Exception as e:
            logger.warning('Failed to log proxy interaction: %s', e)

        if total_tokens > 0:
            try:
                UsageTrackingService.record_usage(
                    tenant_id=endpoint.tenant_id,
                    user_identifier='',
                    provider=provider,
                    model=model or endpoint.agent_type,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cache_read_tokens=cache_read_tokens,
                    cache_write_tokens=cache_write_tokens,
                    endpoint=endpoint,
                    deployment_id_ext=endpoint.deployment_id_ext,
                )
            except Exception as e:
                logger.warning('Failed to record proxy usage: %s', e)

    @staticmethod
    def _parse_provider_response(provider, response_body):
        """Extract canonical token counts and the output text from an upstream response."""
        result = parse_usage(response_body, provider)
        try:
            if isinstance(response_body, bytes):
                text = response_body.decode('utf-8', errors='replace')
            else:
                text = str(response_body)

            if text.lstrip().startswith(('data:', 'event:')):
                text_content = _extract_sse_text(response_body if isinstance(response_body, bytes) else response_body.encode())
                result['output_text'] = text_content
            else:
                data = json.loads(text)

                choices = data.get('choices', [])
                if choices:
                    msg = choices[0].get('message', {})
                    result['output_text'] = msg.get('content', '')

                content = data.get('content', [])
                if content and isinstance(content, list):
                    texts = [c.get('text', '') for c in content if c.get('type') == 'text']
                    result['output_text'] = ''.join(texts)

        except Exception:
            pass
        return result
