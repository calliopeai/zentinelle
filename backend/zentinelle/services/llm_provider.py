"""
Unified LLM provider abstraction.

Supports 20+ providers through a single async streaming interface.
Most providers are OpenAI-compatible (same httpx client, different base URL).
Only Anthropic and Google need custom request/response handling.

Usage:
    from zentinelle.services.llm_provider import stream_chat, detect_provider

    async for chunk in stream_chat(messages, model='claude-sonnet-4-20250514'):
        print(chunk, end='')
"""
import asyncio
import json
import logging
import os
import uuid
from typing import AsyncGenerator, Optional

import httpx

logger = logging.getLogger(__name__)

OPENAI_COMPAT_PROVIDERS = {
    'openai': {
        'base_url': 'https://api.openai.com/v1',
        'env': 'OPENAI_API_KEY',
    },
    'mistral': {
        'base_url': 'https://api.mistral.ai/v1',
        'env': 'MISTRAL_API_KEY',
    },
    'deepseek': {
        'base_url': 'https://api.deepseek.com/v1',
        'env': 'DEEPSEEK_API_KEY',
    },
    'fireworks': {
        'base_url': 'https://api.fireworks.ai/inference/v1',
        'env': 'FIREWORKS_API_KEY',
    },
    'together': {
        'base_url': 'https://api.together.xyz/v1',
        'env': 'TOGETHER_API_KEY',
    },
    'groq': {
        'base_url': 'https://api.groq.com/openai/v1',
        'env': 'GROQ_API_KEY',
    },
    'cerebras': {
        'base_url': 'https://api.cerebras.ai/v1',
        'env': 'CEREBRAS_API_KEY',
    },
    'sambanova': {
        'base_url': 'https://api.sambanova.ai/v1',
        'env': 'SAMBANOVA_API_KEY',
    },
    'nvidia': {
        'base_url': 'https://integrate.api.nvidia.com/v1',
        'env': 'NVIDIA_API_KEY',
    },
    'perplexity': {
        'base_url': 'https://api.perplexity.ai',
        'env': 'PERPLEXITY_API_KEY',
    },
    'xai': {
        'base_url': 'https://api.x.ai/v1',
        'env': 'XAI_API_KEY',
    },
    'openrouter': {
        'base_url': 'https://openrouter.ai/api/v1',
        'env': 'OPENROUTER_API_KEY',
    },
    'litellm': {
        'base_url': os.environ.get('LITELLM_URL', 'http://localhost:4000'),
        'env': 'LITELLM_API_KEY',
    },
    'ollama': {
        'base_url': os.environ.get(
            'OLLAMA_URL', 'http://localhost:11434'
        ) + '/v1',
        'env': None,
    },
    'lmstudio': {
        'base_url': os.environ.get(
            'LMSTUDIO_URL', 'http://localhost:1234'
        ) + '/v1',
        'env': None,
    },
    'cohere': {
        'base_url': 'https://api.cohere.com/v2',
        'env': 'COHERE_API_KEY',
    },
    'ai21': {
        'base_url': 'https://api.ai21.com/studio/v1',
        'env': 'AI21_API_KEY',
    },
    'huggingface': {
        'base_url': 'https://api-inference.huggingface.co/models',
        'env': 'HF_API_TOKEN',
    },
}


def shared_model_id() -> str:
    """The model id the shared OpenAI-compatible endpoint serves, or ''.

    The installer points Zentinelle at the shared in-cluster model
    (calliope-installer#446) with three variables: LMSTUDIO_URL (the endpoint,
    without /v1), DEFAULT_LLM_PROVIDER=lmstudio and ASSISTANT_MODEL (the id it
    serves). Only that combination counts, so a developer's local LM Studio or
    an ASSISTANT_MODEL on its own changes nothing.
    """
    if not os.environ.get('LMSTUDIO_URL'):
        return ''
    if os.environ.get('DEFAULT_LLM_PROVIDER') != 'lmstudio':
        return ''
    return os.environ.get('ASSISTANT_MODEL', '').strip()


def detect_provider(model_id: str) -> str:
    """Auto-detect provider from model ID prefix/name.

    The shared model's id wins first: a vLLM serving 'meta-llama/...' or
    'mistralai/...' would otherwise be sent to Together or Mistral by name.
    """
    shared = shared_model_id()
    if shared and model_id.strip() == shared:
        return 'lmstudio'
    m = model_id.lower()
    if m.startswith('amazon/') or 'ergo' in m:
        return 'openrouter'
    if 'claude' in m:
        return 'anthropic'
    if m.startswith(('gpt', 'o1', 'o3', 'o4')):
        return 'openai'
    if 'gemini' in m:
        return 'google'
    if 'mistral' in m or 'mixtral' in m:
        return 'mistral'
    if 'command' in m:
        return 'cohere'
    if 'deepseek' in m:
        return 'deepseek'
    if 'llama' in m:
        return 'together'
    if 'jamba' in m:
        return 'ai21'
    return os.environ.get('DEFAULT_LLM_PROVIDER', 'openai')


def _env_api_key(provider: str) -> str:
    """Fetch provider API key from environment variables only."""
    if provider == 'anthropic':
        return os.environ.get('ANTHROPIC_API_KEY', '')
    if provider == 'google':
        return os.environ.get('GOOGLE_API_KEY', '')
    config = OPENAI_COMPAT_PROVIDERS.get(provider, {})
    env_var = config.get('env')
    if not env_var:
        return ''
    return os.environ.get(env_var, '')


def get_api_key(provider: str, tenant_id: str = None) -> str:
    """Get API key for a provider.

    Resolution order:
      1. Tenant-specific encrypted key from LLMProviderKey (portal-managed)
      2. Environment variable (deployment-level)

    NOTE: This function does ORM access. Don't call it from async code —
    look up the key with this in sync context, then pass into async.
    """
    if tenant_id:
        try:
            from zentinelle.models import LLMProviderKey
            obj = LLMProviderKey.objects.filter(
                tenant_id=tenant_id,
                provider=provider,
                is_active=True,
            ).first()
            if obj:
                key = obj.get_key()
                if key:
                    return key
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                "Failed to load tenant key for %s: %s", provider, e
            )

    return _env_api_key(provider)


def _hash_action(name: str, args: dict) -> str:
    """Stable hash for (tool_name, args) so the frontend can confirm a specific call."""
    import hashlib
    payload = json.dumps({'name': name, 'args': args or {}}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _deny_model_route(
        message,
        *,
        tenant_id=None,
        provider='',
        model='',
        policy=None):
    """Record a redacted route denial, then fail closed for the caller."""
    trace_id = str(uuid.uuid4())
    if tenant_id:
        try:
            from zentinelle.models import AuditLog
            AuditLog.log(
                tenant_id=tenant_id,
                action='model_route.denied',
                resource_type='model_route',
                resource_id=f'{provider}/{model}',
                changes={
                    'decision': 'deny'},
                metadata={
                    'trace_id': trace_id,
                    'provider': provider,
                    'model': model,
                    'policy_id': str(
                        getattr(
                            policy,
                            'id',
                            '') or ''),
                    'policy_version': getattr(
                        policy,
                        'version',
                        None)},
            )
        except Exception:
            logger.warning('Unable to audit model route denial', exc_info=True)
    raise RuntimeError(f'{message} [trace_id={trace_id}]')


def _check_model_route(model: str, provider: str, tenant_id: str = None):
    """Fail closed for a model explicitly disabled or unavailable by admins."""
    from zentinelle.models import AIModel
    policy_versions = []
    registered = AIModel.objects.filter(
        model_id=model, provider__slug=provider).first()
    if registered and (
            not registered.is_available or registered.deprecated or not registered.enabled_for_chat):
        _deny_model_route(
            f'Model route is disabled: {provider}/{model}',
            tenant_id=tenant_id,
            provider=provider,
            model=model)
    if registered and tenant_id:
        from zentinelle.models import OrganizationModelApproval
        approval = OrganizationModelApproval.objects.filter(
            tenant_id=tenant_id, model=registered).first()
        if approval and not approval.is_usable:
            _deny_model_route(
                f'Model route is not approved for tenant: {provider}/{model}',
                tenant_id=tenant_id,
                provider=provider,
                model=model)
    if tenant_id:
        # Provider calls can originate outside an AgentEndpoint (for example,
        # the portal assistant). Apply tenant organization model restrictions
        # here as the last boundary before credentials/provider access.
        from zentinelle.models import Policy
        from zentinelle.services.evaluators.model_restriction import \
            ModelRestrictionEvaluator
        for policy in Policy.objects.filter(
            tenant_id=tenant_id,
            policy_type=Policy.PolicyType.MODEL_RESTRICTION,
            enabled=True,
            scope_type=Policy.ScopeType.ORGANIZATION,
            enforcement=Policy.Enforcement.ENFORCE,
        ).order_by(
                '-priority',
                'id'):
            try:
                policy_versions.append(
                    {'id': str(policy.id), 'version': getattr(policy, 'version', None)})
                result = ModelRestrictionEvaluator().evaluate(
                    policy, 'llm:invoke', None, {
                        'model': model, 'provider': provider}, dry_run=False, )
            except Exception:
                _deny_model_route(
                    f'Model route policy evaluation failed: {
                        policy.id}',
                    tenant_id=tenant_id,
                    provider=provider,
                    model=model,
                    policy=policy)
            if not result.passed:
                _deny_model_route(
                    f'Model route denied by policy {
                        policy.id}: {
                        result.message}',
                    tenant_id=tenant_id,
                    provider=provider,
                    model=model,
                    policy=policy)
    if tenant_id:
        try:
            from zentinelle.models import AuditLog
            AuditLog.log(
                tenant_id=tenant_id,
                action='model_route.allowed',
                resource_type='model_route',
                resource_id=f'{provider}/{model}',
                changes={
                    'decision': 'allow'},
                metadata={
                    'provider': provider,
                    'model': model,
                    'registered_model_id': str(
                        getattr(
                            registered,
                            'id',
                            '') or ''),
                    'policy_versions': policy_versions,
                },
            )
        except Exception:
            logger.warning(
                'Unable to audit model route admission',
                exc_info=True)


def _check_tool_route(
        tool_name: str,
        tool_args: dict,
        tenant_id: str,
        *,
        approval_token: str = '',
        user_id: str = '',
        endpoint_id: str = ''):
    """Authorize tool and exact arguments before any tool side effect."""
    if not tenant_id:
        raise RuntimeError('Tool execution requires a tenant')
    if not isinstance(tool_args, dict):
        raise RuntimeError('Tool execution arguments must be an object')
    from zentinelle.models import Policy
    from zentinelle.services.evaluators.tool_permission import \
        ToolPermissionEvaluator
    policies = None
    if endpoint_id:
        from zentinelle.models import AgentEndpoint
        endpoint = AgentEndpoint.objects.filter(
            tenant_id=tenant_id, id=endpoint_id).first()
        if endpoint is None:
            raise RuntimeError(
                'Tool execution endpoint is not registered in this tenant')
        from zentinelle.services.policy_engine import PolicyEngine
        policies = PolicyEngine().get_effective_policies(
            endpoint, user_id=user_id or None, use_cache=False)
        policies = [policy for policy in policies
                    if policy.policy_type == Policy.PolicyType.TOOL_PERMISSION and
                    policy.enforcement == Policy.Enforcement.ENFORCE and policy.enabled]
    else:
        policies = Policy.objects.filter(
            tenant_id=tenant_id, policy_type=Policy.PolicyType.TOOL_PERMISSION,
            enabled=True, enforcement=Policy.Enforcement.ENFORCE,
            scope_type=Policy.ScopeType.ORGANIZATION,
        ).order_by('-priority', 'id')
    for policy in policies:
        try:
            result = ToolPermissionEvaluator().evaluate(
                policy, 'tool_call', user_id or None,
                {'tool_name': tool_name, 'tool_args': dict(tool_args or {}),
                 'approval_token': approval_token, '_tenant_id': tenant_id,
                 '_endpoint_id': endpoint_id},
            )
        except Exception as exc:
            _deny_model_route(
                f'Tool policy evaluation failed: {
                    policy.id}',
                tenant_id=tenant_id,
                provider='tool',
                model=tool_name,
                policy=policy)
            raise exc
        if not result.passed:
            _deny_model_route(
                f'Tool {tool_name} denied by policy {
                    policy.id}: {
                    result.message}',
                tenant_id=tenant_id,
                provider='tool',
                model=tool_name,
                policy=policy)


async def agentic_chat(
    messages: list[dict],
    model: str,
    provider: Optional[str] = None,
    temperature: float = 0.7,
    max_tokens: int = 4096,
    system_prompt: Optional[str] = None,
    tenant_id: Optional[str] = None,
    max_tool_iterations: int = 6,
    approved_actions: Optional[list[str]] = None,
    actor: Optional[str] = None,
    endpoint_id: Optional[str] = None,
) -> AsyncGenerator[dict, None]:
    """Tool-use loop for the assistant — streams progressively.

    Yields structured events:
      {'type': 'tool_call', 'name': str, 'args': dict, 'hash': str}
      {'type': 'tool_result', 'name': str, 'result': dict}
      {'type': 'pending_action', 'name': str, 'args': dict, 'hash': str, 'preview': str}
      {'type': 'text', 'content': str}              # streamed deltas
      {'type': 'navigation', 'path': str, 'label': str}
      {'type': 'done'}

    approved_actions: list of action hashes the user has approved this session.
    actor: identifier for audit logging (e.g. user.id or 'open-mode').

    Anthropic and OpenAI both support tools. Other providers fall through.
    """
    if not provider:
        provider = detect_provider(model)

    if tenant_id:
        await asyncio.to_thread(_check_model_route, model, provider, tenant_id)

    if tenant_id:
        api_key = await asyncio.to_thread(get_api_key, provider, tenant_id)
    else:
        api_key = _env_api_key(provider)

    approved = set(approved_actions or [])

    if provider == 'anthropic':
        async for ev in _anthropic_tool_loop(
            messages, model, api_key, temperature, max_tokens,
            system_prompt, tenant_id, max_tool_iterations,
            approved, actor,
            endpoint_id,
        ):
            yield ev
        return

    if provider in OPENAI_COMPAT_PROVIDERS or provider == 'openai':
        async for ev in _openai_tool_loop(
            messages, model, provider, api_key,
            temperature, max_tokens, system_prompt, tenant_id,
            max_tool_iterations, approved, actor,
            endpoint_id,
        ):
            yield ev
        return

    if provider == 'google':
        async for ev in _gemini_tool_loop(
            messages, model, api_key, temperature, max_tokens,
            system_prompt, tenant_id, max_tool_iterations,
            approved, actor,
            endpoint_id,
        ):
            yield ev
        return

    # Fallback: plain text stream, no tools
    async for chunk in stream_chat(
        messages, model, provider, temperature, max_tokens,
        system_prompt, tenant_id,
    ):
        yield {'type': 'text', 'content': chunk}
    yield {'type': 'done'}


def _resource_id_from_args(name: str, args: dict,
                           result_obj: dict) -> tuple[str, str]:
    """Pull (resource_type, resource_id) from a tool's args/result, best-effort."""
    a = args or {}
    r = result_obj if isinstance(result_obj, dict) else {}
    if name in ('create_policy', 'update_policy', 'toggle_policy'):
        return ('policy', str(a.get('policy_id') or r.get('policy_id') or ''))
    if name in ('create_risk', 'update_risk', 'review_risk'):
        return ('risk', str(a.get('risk_id') or r.get('risk_id') or ''))
    if name in ('acknowledge_incident', 'resolve_incident'):
        return (
            'incident', str(
                a.get('incident_id') or r.get('incident_id') or ''))
    if name == 'acknowledge_alert':
        return ('alert', str(a.get('alert_id') or r.get('alert_id') or ''))
    if name in ('run_compliance_check', 'generate_compliance_report'):
        return ('compliance_assessment', str(r.get('assessment_id') or ''))
    return ('assistant_action', '')


async def _execute_tool_with_audit(
        name: str,
        args: dict,
        tenant_id: str,
        actor: Optional[str],
        endpoint_id: str = '') -> str:
    """Execute a tool and write an audit log entry for mutations."""
    from zentinelle.services.llm_tools import MUTATION_TOOLS, execute_tool

    await asyncio.to_thread(_check_tool_route, name, args, tenant_id,
                            endpoint_id=endpoint_id, user_id=actor or '')
    result_str = await asyncio.to_thread(execute_tool, name, args, tenant_id)

    if name in MUTATION_TOOLS:
        try:
            result_obj = json.loads(result_str)
        except json.JSONDecodeError:
            result_obj = {}

        def _audit():
            from zentinelle.models import AuditLog
            res_type, res_id = _resource_id_from_args(name, args, result_obj)
            AuditLog.log(
                tenant_id=tenant_id,
                action=f'assistant.{name}',
                resource_type=res_type,
                resource_id=res_id,
                resource_name=str(
                    args.get(
                        'name',
                        '') or '')[
                    :255],
                ext_user_id=actor or 'ai_assistant',
                changes={
                    'args': args},
                metadata={
                    'tool': name,
                    'success': bool(
                        result_obj.get('success'))},
            )

        try:
            await asyncio.to_thread(_audit)
        except Exception as e:
            logger.warning('Audit log write failed for %s: %s', name, e)

    return result_str


async def _process_tool_calls(
        content_blocks: list,
        tenant_id: str,
        approved: set,
        actor: Optional[str],
        endpoint_id: str = ''):
    """Yield events for tool_use blocks. Returns list of tool_result blocks
    to send back to the model.

    Tools that require confirmation and aren't pre-approved emit a
    'pending_action' event instead of executing — and the tool result fed
    back to the model says "awaiting user approval".
    """
    from zentinelle.services.llm_tools import \
        MUTATION_TOOLS as REQUIRES_CONFIRMATION

    tool_results = []
    for block in content_blocks:
        if block.get('type') != 'tool_use':
            continue
        tool_name = block.get('name', '')
        tool_args = block.get('input', {}) or {}
        tool_use_id = block.get('id', '')
        action_hash = _hash_action(tool_name, tool_args)

        needs_confirm = (
            tool_name in REQUIRES_CONFIRMATION
        )

        if needs_confirm:
            preview = _format_action_preview(tool_name, tool_args)
            yield {
                'type': 'pending_action',
                'name': tool_name,
                'args': tool_args,
                'hash': action_hash,
                'preview': preview,
            }
            pending_msg = {
                'pending_confirmation': True,
                'message': (
                    f'Action "{tool_name}" is awaiting user confirmation. '
                    f'Tell the user what you intend to do and that they '
                    f'must click Approve to proceed.'
                ),
            }
            tool_results.append({
                'type': 'tool_result',
                'tool_use_id': tool_use_id,
                'content': json.dumps(pending_msg),
            })
            continue

        yield {
            'type': 'tool_call',
            'name': tool_name,
            'args': tool_args,
            'hash': action_hash,
        }

        result_str = await _execute_tool_with_audit(
            tool_name, tool_args, tenant_id, actor, endpoint_id
        )
        try:
            result_obj = json.loads(result_str)
        except json.JSONDecodeError:
            result_obj = {'raw': result_str}

        yield {
            'type': 'tool_result',
            'name': tool_name,
            'result': result_obj,
        }

        nav = result_obj.get('navigation') if isinstance(
            result_obj, dict) else None
        if nav and isinstance(nav, dict):
            yield {
                'type': 'navigation',
                'path': nav.get('path', ''),
                'label': nav.get('label', ''),
            }

        tool_results.append({
            'type': 'tool_result',
            'tool_use_id': tool_use_id,
            'content': result_str,
        })

    yield {'type': '__results__', 'results': tool_results}


def _format_action_preview(name: str, args: dict) -> str:
    """Short human-readable description of a pending action."""
    if name == 'create_policy':
        return f"Create policy '{
            args.get(
                'name',
                '?')}' ({
            args.get(
                'policy_type',
                '?')})"
    if name == 'update_policy':
        return f"Update policy {args.get('policy_id', '?')}"
    if name == 'create_risk':
        return f"Add risk '{args.get('name', '?')}'"
    if name == 'toggle_policy':
        return f"Toggle policy {args.get('policy_id', '?')}"
    if name == 'acknowledge_incident':
        return f"Acknowledge incident {args.get('incident_id', '?')}"
    if name == 'resolve_incident':
        return f"Resolve incident {args.get('incident_id', '?')}"
    if name == 'run_compliance_check':
        return "Run compliance assessment now"
    return f"{name}({json.dumps(args)[:120]})"


async def _anthropic_tool_loop(messages, model, api_key, temperature,
                               max_tokens, system_prompt, tenant_id,
                               max_iter, approved, actor, endpoint_id=''):
    from zentinelle.services.llm_tools import TOOL_SCHEMAS

    convo = list(messages)
    headers = {
        'Content-Type': 'application/json',
        'x-api-key': api_key,
        'anthropic-version': '2023-06-01',
    }

    for _ in range(max_iter):
        body = {
            'model': model,
            'messages': convo,
            'max_tokens': max_tokens,
            'temperature': temperature,
            'tools': TOOL_SCHEMAS,
            'stream': True,
        }
        if system_prompt:
            body['system'] = system_prompt

        # Per-block accumulator: index → block dict
        blocks: dict = {}
        stop_reason = None

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                'POST',
                'https://api.anthropic.com/v1/messages',
                headers=headers, json=body,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith('data: '):
                        continue
                    raw = line[6:].strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    et = ev.get('type')
                    if et == 'content_block_start':
                        idx = ev.get('index')
                        cb = ev.get('content_block', {}) or {}
                        kind = cb.get('type')
                        if kind == 'text':
                            blocks[idx] = {'type': 'text', 'text': ''}
                        elif kind == 'tool_use':
                            blocks[idx] = {
                                'type': 'tool_use',
                                'id': cb.get('id', ''),
                                'name': cb.get('name', ''),
                                'input': '',
                            }
                    elif et == 'content_block_delta':
                        idx = ev.get('index')
                        delta = ev.get('delta', {}) or {}
                        block = blocks.get(idx)
                        if not block:
                            continue
                        dt = delta.get('type')
                        if dt == 'text_delta':
                            piece = delta.get('text', '')
                            block['text'] += piece
                            if piece:
                                yield {'type': 'text', 'content': piece}
                        elif dt == 'input_json_delta':
                            block['input'] += delta.get('partial_json', '')
                    elif et == 'content_block_stop':
                        idx = ev.get('index')
                        block = blocks.get(idx)
                        if block and block.get('type') == 'tool_use':
                            try:
                                block['input'] = json.loads(
                                    block['input'] or '{}')
                            except json.JSONDecodeError:
                                block['input'] = {}
                    elif et == 'message_delta':
                        sr = (ev.get('delta') or {}).get('stop_reason')
                        if sr:
                            stop_reason = sr
                    elif et == 'message_stop':
                        pass

        # Reconstruct ordered content_blocks list for the assistant turn
        content_blocks = [blocks[i] for i in sorted(blocks.keys())]

        if stop_reason != 'tool_use':
            break

        convo.append({'role': 'assistant', 'content': content_blocks})

        tool_results = []
        async for ev in _process_tool_calls(content_blocks, tenant_id, approved, actor, endpoint_id):
            if ev.get('type') == '__results__':
                tool_results = ev['results']
            else:
                yield ev

        if not tool_results:
            break

        # If every tool call was pending, stop the loop — user must approve
        # before we re-prompt.
        all_pending = all(
            isinstance(tr.get('content'), str)
            and 'pending_confirmation' in tr['content']
            for tr in tool_results
        )
        convo.append({'role': 'user', 'content': tool_results})
        if all_pending:
            # Let the model produce a one-pass explanation, then stop.
            # We do another iteration so the model can narrate, but it
            # won't be able to call the same tool again until approved.
            pass

    yield {'type': 'done'}


def _openai_token_param(model: str) -> str:
    """Newer OpenAI models (GPT-5+, o-series) reject 'max_tokens' and require
    'max_completion_tokens'. Legacy models (gpt-4o, gpt-4-turbo, etc.) still
    use 'max_tokens'. Pick correctly per model.
    """
    m = model.lower()
    # Reasoning models
    if m.startswith(('o1', 'o3', 'o4')):
        return 'max_completion_tokens'
    # GPT-5 family and newer
    if m.startswith(('gpt-5', 'gpt-6', 'gpt-7')
                    ) or m.startswith('chat-latest'):
        return 'max_completion_tokens'
    return 'max_tokens'


async def _openai_tool_loop(messages, model, provider, api_key, temperature,
                            max_tokens, system_prompt, tenant_id, max_iter,
                            approved, actor, endpoint_id=''):
    """OpenAI-style function calling. Translates our schemas, accumulates
    tool_call deltas from the stream, dispatches, feeds back as tool messages.
    """
    from zentinelle.services.llm_tools import TOOL_SCHEMAS

    config = OPENAI_COMPAT_PROVIDERS.get(
        provider, OPENAI_COMPAT_PROVIDERS['openai']
    )
    base_url = config['base_url']
    token_param = (
        _openai_token_param(model) if provider == 'openai' else 'max_tokens'
    )

    # OpenAI tool schema: {type: function, function: {name, description,
    # parameters}}
    openai_tools = [
        {
            'type': 'function',
            'function': {
                'name': t['name'],
                'description': t.get('description', ''),
                'parameters': t.get('input_schema', {'type': 'object', 'properties': {}}),
            },
        }
        for t in TOOL_SCHEMAS
    ]

    convo = []
    if system_prompt:
        convo.append({'role': 'system', 'content': system_prompt})
    convo.extend(messages)

    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    for _ in range(max_iter):
        body = {
            'model': model,
            'messages': convo,
            'temperature': temperature,
            token_param: max_tokens,
            'stream': True,
            'tools': openai_tools,
            'tool_choice': 'auto',
        }
        # Reasoning models reject custom temperature
        if token_param == 'max_completion_tokens':
            body.pop('temperature', None)

        # Accumulators
        text_buf = ''
        tool_calls: dict = {}  # index → {id, name, arguments}
        finish_reason = None

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                'POST', f'{base_url}/chat/completions',
                headers=headers, json=body,
            ) as resp:
                if resp.status_code >= 400:
                    body_txt = ''
                    try:
                        body_bytes = await resp.aread()
                        body_txt = body_bytes.decode(
                            'utf-8', errors='ignore')[:500]
                    except Exception:
                        pass
                    if resp.status_code == 404:
                        raise RuntimeError(
                            f"Model '{model}' is not available on {provider} for "
                            f"chat completions. It may be a non-chat model "
                            f"(audio, image, realtime) or have been deprecated."
                            + (f" {body_txt}" if body_txt else "")
                        )
                    logger.warning(
                        "%s /chat/completions %d for %s: %s",
                        provider, resp.status_code, model, body_txt,
                    )
                    raise RuntimeError(
                        f"{provider} rejected request ({
                            resp.status_code}): {body_txt}")
                async for line in resp.aiter_lines():
                    if not line.startswith('data: '):
                        continue
                    raw = line[6:].strip()
                    if raw == '[DONE]':
                        break
                    try:
                        chunk = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    choice = (chunk.get('choices') or [{}])[0]
                    delta = choice.get('delta', {}) or {}
                    fr = choice.get('finish_reason')
                    if fr:
                        finish_reason = fr

                    txt = delta.get('content')
                    if txt:
                        text_buf += txt
                        yield {'type': 'text', 'content': txt}

                    for tc in delta.get('tool_calls', []) or []:
                        idx = tc.get('index', 0)
                        slot = tool_calls.setdefault(idx, {
                            'id': '', 'name': '', 'arguments': '',
                        })
                        if tc.get('id'):
                            slot['id'] = tc['id']
                        fn = tc.get('function', {}) or {}
                        if fn.get('name'):
                            slot['name'] = fn['name']
                        if fn.get('arguments'):
                            slot['arguments'] += fn['arguments']

        if finish_reason != 'tool_calls' or not tool_calls:
            break

        # Build assistant message with the tool calls
        ordered = [tool_calls[i] for i in sorted(tool_calls.keys())]
        convo.append({
            'role': 'assistant',
            'content': text_buf or None,
            'tool_calls': [
                {
                    'id': tc['id'],
                    'type': 'function',
                    'function': {
                        'name': tc['name'],
                        'arguments': tc['arguments'],
                    },
                }
                for tc in ordered
            ],
        })

        any_pending = False
        any_executed = False
        for tc in ordered:
            try:
                args = json.loads(tc['arguments'] or '{}')
            except json.JSONDecodeError:
                args = {}
            name = tc['name']
            action_hash = _hash_action(name, args)

            from zentinelle.services.llm_tools import \
                MUTATION_TOOLS as REQUIRES_CONFIRMATION
            needs_confirm = (
                name in REQUIRES_CONFIRMATION
            )

            if needs_confirm:
                any_pending = True
                yield {
                    'type': 'pending_action',
                    'name': name,
                    'args': args,
                    'hash': action_hash,
                    'preview': _format_action_preview(name, args),
                }
                convo.append({
                    'role': 'tool',
                    'tool_call_id': tc['id'],
                    'content': json.dumps({
                        'pending_confirmation': True,
                        'message': 'Awaiting user approval.',
                    }),
                })
                continue

            # Treat model-supplied tool arguments as untrusted content too;
            # reject instruction-shaped payloads before invoking any tool.
            from zentinelle.services.assistant_guardrails import \
                check_untrusted_content
            argument_check = check_untrusted_content(
                json.dumps(args, default=str))
            if not argument_check.allowed:
                yield {'type': 'error', 'message': 'assistant_guardrail_denied'}
                return

            yield {'type': 'tool_call', 'name': name, 'args': args, 'hash': action_hash}
            result_str = await _execute_tool_with_audit(
                name, args, tenant_id, actor, endpoint_id
            )
            any_executed = True
            try:
                result_obj = json.loads(result_str)
            except json.JSONDecodeError:
                result_obj = {'raw': result_str}
            indirect_check = check_untrusted_content(result_str)
            if not indirect_check.allowed:
                yield {'type': 'error', 'message': 'assistant_guardrail_denied'}
                return
            yield {'type': 'tool_result', 'name': name, 'result': result_obj}
            nav = result_obj.get('navigation') if isinstance(
                result_obj, dict) else None
            if nav and isinstance(nav, dict):
                yield {
                    'type': 'navigation',
                    'path': nav.get('path', ''),
                    'label': nav.get('label', ''),
                }
            convo.append({
                'role': 'tool',
                'tool_call_id': tc['id'],
                'content': result_str,
            })

        if any_pending and not any_executed:
            # All calls pending — let model narrate once more then stop.
            pass

    yield {'type': 'done'}


# JSON Schema keys Gemini's functionDeclarations accepts. Anything else
# (default, additionalProperties, $schema, $ref, oneOf/anyOf/allOf,
# patternProperties, const, examples, title) trips a 400 INVALID_ARGUMENT.
_GEMINI_SCHEMA_KEYS = frozenset({
    'type', 'description', 'enum', 'properties', 'required',
    'items', 'nullable', 'format', 'minimum', 'maximum',
    'minItems', 'maxItems', 'minLength', 'maxLength',
})


def _sanitize_schema_for_gemini(schema):
    """Recursively strip JSON Schema fields Gemini doesn't accept.

    Gemini's OpenAPI-subset schema is strict — passing unsupported keys
    like 'default' or 'additionalProperties' returns 400. We walk the tree
    and keep only the supported keys.
    """
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k not in _GEMINI_SCHEMA_KEYS:
                continue
            if k == 'properties' and isinstance(v, dict):
                out[k] = {
                    pk: _sanitize_schema_for_gemini(pv) for pk,
                    pv in v.items()}
            elif k == 'items':
                out[k] = _sanitize_schema_for_gemini(v)
            else:
                out[k] = v
        return out
    if isinstance(schema, list):
        return [_sanitize_schema_for_gemini(x) for x in schema]
    return schema


async def _gemini_tool_loop(messages, model, api_key, temperature,
                            max_tokens, system_prompt, tenant_id,
                            max_iter, approved, actor, endpoint_id=''):
    """Google Gemini function-calling loop.

    Gemini's envelope differs from Anthropic/OpenAI in three load-bearing
    ways:
      1. Roles are 'user' | 'model' (not 'assistant'); system goes in
         'systemInstruction', not the contents array.
      2. Tools are declared as a single tools entry containing a
         functionDeclarations array; each declaration uses 'parameters'
         instead of 'input_schema' and rejects unknown JSON Schema keys.
      3. Tool calls/results are 'parts' on a turn — a single model turn
         may contain multiple functionCall parts, and they all get
         answered in one user turn full of functionResponse parts.
    """
    from zentinelle.services.llm_tools import \
        MUTATION_TOOLS as REQUIRES_CONFIRMATION
    from zentinelle.services.llm_tools import TOOL_SCHEMAS

    function_declarations = [
        {
            'name': t['name'],
            'description': t.get('description', ''),
            'parameters': _sanitize_schema_for_gemini(
                t.get('input_schema', {'type': 'object', 'properties': {}})
            ),
        }
        for t in TOOL_SCHEMAS
    ]
    tools_payload = [{'functionDeclarations': function_declarations}]

    # Translate the inbound chat history into Gemini's contents/parts shape.
    # Inbound messages may carry plain 'content' strings (early turns) or
    # already be in Gemini parts form (we never round-trip that here, so
    # treat them as text).
    contents: list = []
    for msg in messages:
        role = 'user' if msg.get('role') == 'user' else 'model'
        text = msg.get('content', '')
        if isinstance(text, list):
            # Defensive — flatten to text if a structured payload slipped in
            text = ''.join(
                p.get('text', '') for p in text if isinstance(p, dict)
            )
        contents.append({'role': role, 'parts': [{'text': str(text)}]})

    url = (
        f'https://generativelanguage.googleapis.com/v1beta/models/'
        f'{model}:streamGenerateContent?alt=sse&key={api_key}'
    )

    for _ in range(max_iter):
        body = {
            'contents': contents,
            'tools': tools_payload,
            'generationConfig': {
                'temperature': temperature,
                'maxOutputTokens': max_tokens,
            },
        }
        if system_prompt:
            body['systemInstruction'] = {'parts': [{'text': system_prompt}]}

        # Accumulate parts in arrival order so we preserve the model's
        # interleaving of text and functionCall parts when we echo the
        # turn back into 'contents'.
        assistant_parts: list = []
        function_calls: list = []  # [{name, args}]

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream('POST', url, json=body) as resp:
                if resp.status_code >= 400:
                    body_txt = ''
                    try:
                        body_bytes = await resp.aread()
                        body_txt = body_bytes.decode(
                            'utf-8', errors='ignore')[:500]
                    except Exception:
                        pass
                    logger.warning(
                        'google streamGenerateContent %d for %s: %s',
                        resp.status_code, model, body_txt,
                    )
                    raise RuntimeError(
                        f'google rejected request ({
                            resp.status_code}): {body_txt}')
                async for line in resp.aiter_lines():
                    if not line.startswith('data: '):
                        continue
                    raw = line[6:].strip()
                    if not raw:
                        continue
                    try:
                        chunk = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    candidates = chunk.get('candidates') or []
                    if not candidates:
                        continue
                    parts = (
                        (candidates[0].get('content') or {}).get('parts') or []
                    )
                    for part in parts:
                        if 'text' in part and part.get('text') is not None:
                            text_piece = part['text']
                            assistant_parts.append({'text': text_piece})
                            if text_piece:
                                yield {'type': 'text', 'content': text_piece}
                        elif 'functionCall' in part:
                            fc = part.get('functionCall') or {}
                            name = fc.get('name', '')
                            args = fc.get('args') or {}
                            assistant_parts.append({
                                'functionCall': {'name': name, 'args': args},
                            })
                            function_calls.append({'name': name, 'args': args})

        if not function_calls:
            break

        # Echo the model's turn (text + functionCall parts) back so its
        # next prompt has the same context the model just produced.
        contents.append({'role': 'model', 'parts': assistant_parts})

        # Build one user turn full of functionResponse parts — Gemini
        # expects all tool answers for one model turn batched together.
        response_parts: list = []
        any_executed = False
        any_pending = False
        for call in function_calls:
            name = call['name']
            args = call['args'] or {}
            action_hash = _hash_action(name, args)
            needs_confirm = (
                name in REQUIRES_CONFIRMATION
            )

            if needs_confirm:
                any_pending = True
                yield {
                    'type': 'pending_action',
                    'name': name,
                    'args': args,
                    'hash': action_hash,
                    'preview': _format_action_preview(name, args),
                }
                response_parts.append({
                    'functionResponse': {
                        'name': name,
                        'response': {
                            'result': (
                                'pending_confirmation: true, '
                                'awaiting user approval'
                            ),
                        },
                    },
                })
                continue

            from zentinelle.services.assistant_guardrails import \
                check_untrusted_content
            argument_check = check_untrusted_content(
                json.dumps(args, default=str))
            if not argument_check.allowed:
                yield {'type': 'error', 'message': 'assistant_guardrail_denied'}
                return
            yield {
                'type': 'tool_call',
                'name': name,
                'args': args,
                'hash': action_hash,
            }
            result_str = await _execute_tool_with_audit(
                name, args, tenant_id, actor, endpoint_id
            )
            any_executed = True
            try:
                result_obj = json.loads(result_str)
            except json.JSONDecodeError:
                result_obj = {'raw': result_str}
            indirect_check = check_untrusted_content(result_str)
            if not indirect_check.allowed:
                yield {'type': 'error', 'message': 'assistant_guardrail_denied'}
                return
            yield {'type': 'tool_result', 'name': name, 'result': result_obj}
            nav = result_obj.get('navigation') if isinstance(
                result_obj, dict) else None
            if nav and isinstance(nav, dict):
                yield {
                    'type': 'navigation',
                    'path': nav.get('path', ''),
                    'label': nav.get('label', ''),
                }
            response_parts.append({
                'functionResponse': {
                    'name': name,
                    # Gemini requires a JSON object under 'response' — wrap
                    # primitives/lists under a 'result' key for consistency.
                    'response': (
                        result_obj
                        if isinstance(result_obj, dict)
                        else {'result': result_obj}
                    ),
                },
            })

        contents.append({'role': 'user', 'parts': response_parts})

        if any_pending and not any_executed:
            # All calls pending — model can narrate, but won't be able to
            # re-call the same tool until the user approves.
            pass

    yield {'type': 'done'}


async def stream_chat(
    messages: list[dict],
    model: str,
    provider: Optional[str] = None,
    temperature: float = 0.7,
    max_tokens: int = 4096,
    system_prompt: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> AsyncGenerator[str, None]:
    """
    Stream a chat completion from any supported provider.

    Dispatches to the appropriate backend based on provider. If provider
    is not specified, it is auto-detected from the model name. If tenant_id
    is provided, looks up tenant-specific encrypted API key first.

    Yields text content chunks as they arrive.
    """
    if not provider:
        provider = detect_provider(model)

    if tenant_id:
        await asyncio.to_thread(_check_model_route, model, provider, tenant_id)

    # Resolve API key BEFORE async path — get_api_key uses Django ORM which
    # can't run inside an async loop without explicit sync_to_async.
    if tenant_id:
        api_key = await asyncio.to_thread(get_api_key, provider, tenant_id)
    else:
        api_key = _env_api_key(provider)

    if provider == 'anthropic':
        async for chunk in _stream_anthropic(
            messages, model, api_key, temperature, max_tokens, system_prompt
        ):
            yield chunk
    elif provider == 'google':
        async for chunk in _stream_google(
            messages, model, api_key, temperature, max_tokens, system_prompt
        ):
            yield chunk
    else:
        async for chunk in _stream_openai_compat(
            messages, model, provider, api_key,
            temperature, max_tokens, system_prompt
        ):
            yield chunk


async def _stream_openai_compat(
    messages, model, provider, api_key, temperature, max_tokens, system_prompt
):
    """Stream from any OpenAI-compatible API."""
    config = OPENAI_COMPAT_PROVIDERS.get(
        provider, OPENAI_COMPAT_PROVIDERS['openai']
    )
    base_url = config['base_url']

    all_messages = []
    if system_prompt:
        all_messages.append({'role': 'system', 'content': system_prompt})
    all_messages.extend(messages)

    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    token_param = (
        _openai_token_param(model) if provider == 'openai' else 'max_tokens'
    )
    body = {
        'model': model,
        'messages': all_messages,
        'stream': True,
        token_param: max_tokens,
    }
    if token_param == 'max_tokens':
        body['temperature'] = temperature

    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream(
            'POST',
            f'{base_url}/chat/completions',
            headers=headers,
            json=body,
        ) as response:
            if response.status_code == 404:
                raise RuntimeError(
                    f"Model '{model}' is not available on {provider} for "
                    f"chat completions. It may be a non-chat model (audio, "
                    f"image, realtime) or have been deprecated."
                )
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith('data: '):
                    continue
                data = line[6:].strip()
                if data == '[DONE]':
                    break
                try:
                    chunk = json.loads(data)
                    delta = chunk.get(
                        'choices', [{}]
                    )[0].get('delta', {})
                    content = delta.get('content', '')
                    if content:
                        yield content
                except (json.JSONDecodeError, IndexError, KeyError):
                    continue


async def _stream_anthropic(
    messages, model, api_key, temperature, max_tokens, system_prompt
):
    """Stream from Anthropic Messages API."""
    headers = {
        'Content-Type': 'application/json',
        'x-api-key': api_key,
        'anthropic-version': '2023-06-01',
    }
    body = {
        'model': model,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': temperature,
        'stream': True,
    }
    if system_prompt:
        body['system'] = system_prompt

    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream(
            'POST',
            'https://api.anthropic.com/v1/messages',
            headers=headers,
            json=body,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith('data: '):
                    continue
                data = line[6:].strip()
                try:
                    chunk = json.loads(data)
                    if chunk.get('type') == 'content_block_delta':
                        delta = chunk.get('delta', {})
                        if delta.get('type') == 'text_delta':
                            yield delta.get('text', '')
                except (json.JSONDecodeError, KeyError):
                    continue


async def _stream_google(
    messages, model, api_key, temperature, max_tokens, system_prompt
):
    """Stream from Google Gemini API."""
    contents = []
    for msg in messages:
        role = 'user' if msg['role'] == 'user' else 'model'
        contents.append({
            'role': role,
            'parts': [{'text': msg['content']}],
        })

    body = {
        'contents': contents,
        'generationConfig': {
            'temperature': temperature,
            'maxOutputTokens': max_tokens,
        },
    }
    if system_prompt:
        body['systemInstruction'] = {'parts': [{'text': system_prompt}]}

    url = (
        f'https://generativelanguage.googleapis.com/v1beta/models/'
        f'{model}:streamGenerateContent?alt=sse&key={api_key}'
    )

    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream('POST', url, json=body) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith('data: '):
                    continue
                try:
                    chunk = json.loads(line[6:])
                    candidates = chunk.get('candidates', [])
                    if candidates:
                        parts = candidates[0].get(
                            'content', {}
                        ).get('parts', [])
                        for part in parts:
                            text = part.get('text', '')
                            if text:
                                yield text
                except (json.JSONDecodeError, KeyError):
                    continue
