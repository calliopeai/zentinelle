"""Policy-as-Code GitOps manifest export, diff, apply, and shadow simulator (#589).

Pure-Python manifest normalization, deterministic diffing, and YAML/JSON
serialization helpers are kept DB-free so they can be unit-tested without
initializing Django.
"""
import copy
import json
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Set

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is installed in backend deps
    yaml = None

MANIFEST_VERSION = '1'

DEFAULT_VALID_POLICY_TYPES = frozenset({
    'system_prompt',
    'ai_guardrail',
    'prompt_injection',
    'model_restriction',
    'context_limit',
    'output_filter',
    'agent_capability',
    'agent_memory',
    'agent_delegation',
    'human_oversight',
    'resource_quota',
    'budget_limit',
    'rate_limit',
    'behavioral_baseline',
    'tool_permission',
    'network_policy',
    'secret_access',
    'data_access',
    'audit_policy',
    'session_policy',
    'session_quota',
    'data_retention',
    'safety_settings',
    'multimodal_policy',
})

DEFAULT_VALID_ENFORCEMENTS = frozenset({
    'enforce',
    'audit',
    'disabled',
})

DEFAULT_VALID_SCOPE_TYPES = frozenset({
    'organization',
    'sub_organization',
    'deployment',
    'endpoint',
    'user',
})

DIFF_FIELDS = (
    'policy_type',
    'enforcement',
    'scope_type',
    'priority',
    'enabled',
    'config',
    'description',
)


class PolicyManifestError(ValueError):
    """Raised when a policy manifest or scenario payload is malformed."""


def _default_valid_policy_types() -> Set[str]:
    try:
        from zentinelle.models.policy import Policy
        return set(Policy.PolicyType.values)
    except Exception:
        return set(DEFAULT_VALID_POLICY_TYPES)


def _default_valid_enforcements() -> Set[str]:
    try:
        from zentinelle.models.policy import Policy
        return set(Policy.Enforcement.values)
    except Exception:
        return set(DEFAULT_VALID_ENFORCEMENTS)


def _default_valid_scope_types() -> Set[str]:
    try:
        from zentinelle.models.policy import Policy
        return set(Policy.ScopeType.values)
    except Exception:
        return set(DEFAULT_VALID_SCOPE_TYPES)


def normalize_policy_spec(
    raw: Dict[str, Any],
    *,
    valid_types: Optional[Iterable[str]] = None,
    valid_enforcements: Optional[Iterable[str]] = None,
    valid_scope_types: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Validate and normalize a single policy specification dictionary."""
    if not isinstance(raw, dict):
        raise PolicyManifestError('Each policy entry must be an object/mapping.')

    name = raw.get('name')
    if not isinstance(name, str) or not name.strip():
        raise PolicyManifestError('Policy "name" is required and must be a non-empty string.')
    name = name.strip()

    policy_type = raw.get('policy_type')
    if not isinstance(policy_type, str) or not policy_type.strip():
        raise PolicyManifestError(f'Policy "{name}": "policy_type" is required.')
    policy_type = policy_type.strip()

    allowed_types = set(valid_types) if valid_types is not None else _default_valid_policy_types()
    if policy_type not in allowed_types:
        raise PolicyManifestError(
            f'Policy "{name}": invalid policy_type "{policy_type}".'
        )

    enforcement = raw.get('enforcement', 'enforce')
    if not isinstance(enforcement, str) or not enforcement.strip():
        raise PolicyManifestError(f'Policy "{name}": "enforcement" must be a string.')
    enforcement = enforcement.strip()

    allowed_enforcements = (
        set(valid_enforcements)
        if valid_enforcements is not None
        else _default_valid_enforcements()
    )
    if enforcement not in allowed_enforcements:
        raise PolicyManifestError(
            f'Policy "{name}": invalid enforcement "{enforcement}". '
            f'Expected one of: {", ".join(sorted(allowed_enforcements))}.'
        )

    scope_type = raw.get('scope_type', 'organization')
    if not isinstance(scope_type, str) or not scope_type.strip():
        raise PolicyManifestError(f'Policy "{name}": "scope_type" must be a string.')
    scope_type = scope_type.strip()

    allowed_scopes = (
        set(valid_scope_types)
        if valid_scope_types is not None
        else _default_valid_scope_types()
    )
    if scope_type not in allowed_scopes:
        raise PolicyManifestError(
            f'Policy "{name}": invalid scope_type "{scope_type}". '
            f'Expected one of: {", ".join(sorted(allowed_scopes))}.'
        )

    priority = raw.get('priority', 0)
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise PolicyManifestError(f'Policy "{name}": "priority" must be an integer.')

    enabled = raw.get('enabled', True)
    if not isinstance(enabled, bool):
        raise PolicyManifestError(f'Policy "{name}": "enabled" must be a boolean.')

    config = raw.get('config', {})
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise PolicyManifestError(f'Policy "{name}": "config" must be a mapping/object.')

    description = raw.get('description', '')
    if description is None:
        description = ''
    if not isinstance(description, str):
        raise PolicyManifestError(f'Policy "{name}": "description" must be a string.')

    return {
        'name': name,
        'policy_type': policy_type,
        'enforcement': enforcement,
        'scope_type': scope_type,
        'priority': priority,
        'enabled': enabled,
        'config': copy.deepcopy(config),
        'description': description,
    }


def extract_manifest_policies(
    manifest: Dict[str, Any],
    *,
    valid_types: Optional[Iterable[str]] = None,
    valid_enforcements: Optional[Iterable[str]] = None,
    valid_scope_types: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Validate a manifest envelope and return normalized policy specs."""
    if not isinstance(manifest, dict):
        raise PolicyManifestError('Manifest must be a mapping/object.')

    version = manifest.get('version')
    if version is not None and str(version) != MANIFEST_VERSION:
        raise PolicyManifestError(
            f'Unsupported manifest version "{version}". Expected "{MANIFEST_VERSION}".'
        )

    policies = manifest.get('policies')
    if not isinstance(policies, list):
        raise PolicyManifestError('Manifest must include a "policies" list.')

    normalized: List[Dict[str, Any]] = []
    seen_names: Set[str] = set()
    for entry in policies:
        spec = normalize_policy_spec(
            entry,
            valid_types=valid_types,
            valid_enforcements=valid_enforcements,
            valid_scope_types=valid_scope_types,
        )
        if spec['name'] in seen_names:
            raise PolicyManifestError(
                f'Duplicate policy name "{spec["name"]}" in manifest.'
            )
        seen_names.add(spec['name'])
        normalized.append(spec)
    return normalized


def compute_manifest_diff(
    existing_by_name: Dict[str, Dict[str, Any]],
    desired_list: List[Dict[str, Any]],
    *,
    valid_types: Optional[Iterable[str]] = None,
    valid_enforcements: Optional[Iterable[str]] = None,
    valid_scope_types: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Compute a deterministic diff between existing policies and desired manifest specs."""
    desired_by_name: Dict[str, Dict[str, Any]] = {}
    for raw_spec in desired_list:
        spec = normalize_policy_spec(
            raw_spec,
            valid_types=valid_types,
            valid_enforcements=valid_enforcements,
            valid_scope_types=valid_scope_types,
        )
        if spec['name'] in desired_by_name:
            raise PolicyManifestError(
                f'Duplicate policy name "{spec["name"]}" in desired manifest.'
            )
        desired_by_name[spec['name']] = spec

    create: List[Dict[str, Any]] = []
    update: List[Dict[str, Any]] = []
    unchanged: List[str] = []
    orphan: List[str] = []

    for name in sorted(desired_by_name.keys()):
        desired = desired_by_name[name]
        if name not in existing_by_name:
            create.append(desired)
            continue

        existing_raw = dict(existing_by_name[name])
        existing_raw.setdefault('name', name)
        existing = normalize_policy_spec(
            existing_raw,
            valid_types=valid_types,
            valid_enforcements=valid_enforcements,
            valid_scope_types=valid_scope_types,
        )

        changes: Dict[str, Dict[str, Any]] = {}
        for field in DIFF_FIELDS:
            if existing[field] != desired[field]:
                changes[field] = {
                    'before': copy.deepcopy(existing[field]),
                    'after': copy.deepcopy(desired[field]),
                }

        if changes:
            update.append({'name': name, 'changes': changes})
        else:
            unchanged.append(name)

    for name in sorted(existing_by_name.keys()):
        if name not in desired_by_name:
            orphan.append(name)

    return {
        'create': create,
        'update': update,
        'unchanged': unchanged,
        'orphan': orphan,
    }


def render_manifest_yaml(manifest: Dict[str, Any]) -> str:
    """Serialize a manifest dictionary to deterministic YAML."""
    if not isinstance(manifest, dict):
        raise PolicyManifestError('Manifest must be a mapping/object.')
    if yaml is None:
        raise PolicyManifestError('PyYAML is required to render YAML manifests.')
    return yaml.safe_dump(
        manifest,
        sort_keys=True,
        default_flow_style=False,
        allow_unicode=True,
    )


def parse_manifest_text(text: str) -> Dict[str, Any]:
    """Parse a JSON or YAML manifest string into a manifest dictionary."""
    if not isinstance(text, str) or not text.strip():
        raise PolicyManifestError('Manifest text must be a non-empty string.')

    stripped = text.strip()
    parsed: Any = None
    if stripped.startswith('{') or stripped.startswith('['):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            if yaml is None:
                raise PolicyManifestError(f'Invalid JSON manifest: {exc}') from exc

    if parsed is None:
        if yaml is None:
            raise PolicyManifestError('PyYAML is required to parse YAML manifests.')
        try:
            parsed = yaml.safe_load(stripped)
        except Exception as exc:
            raise PolicyManifestError(f'Invalid YAML manifest: {exc}') from exc

    if not isinstance(parsed, dict):
        raise PolicyManifestError('Parsed manifest must be a mapping/object.')
    if 'policies' not in parsed or not isinstance(parsed['policies'], list):
        raise PolicyManifestError('Parsed manifest must contain a "policies" list.')
    return parsed


# ---------------------------------------------------------------------------
# Django DB service functions (strictly tenant-scoped by tenant_id)
# ---------------------------------------------------------------------------


def _policy_to_spec(policy) -> Dict[str, Any]:
    return {
        'name': policy.name,
        'policy_type': policy.policy_type,
        'enforcement': policy.enforcement,
        'scope_type': policy.scope_type,
        'priority': int(policy.priority),
        'enabled': bool(policy.enabled),
        'config': copy.deepcopy(policy.config) if isinstance(policy.config, dict) else {},
        'description': policy.description or '',
    }


def export_tenant_manifest(tenant_id: str) -> Dict[str, Any]:
    """Export all policies for a tenant as a deterministic GitOps manifest."""
    from zentinelle.models.policy import Policy

    policies = Policy.objects.filter(tenant_id=tenant_id).order_by('name')
    return {
        'version': MANIFEST_VERSION,
        'tenant_id': str(tenant_id),
        'policies': [_policy_to_spec(p) for p in policies],
    }


def diff_tenant_manifest(tenant_id: str, manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Compute diff between a tenant's current DB policies and a candidate manifest."""
    from zentinelle.models.policy import Policy

    desired = extract_manifest_policies(manifest)
    existing_qs = Policy.objects.filter(tenant_id=tenant_id).order_by('name')
    existing_by_name = {p.name: _policy_to_spec(p) for p in existing_qs}
    return compute_manifest_diff(existing_by_name, desired)


def apply_tenant_manifest(
    tenant_id: str,
    manifest: Dict[str, Any],
    *,
    dry_run: bool = True,
    prune: bool = False,
    actor: str = 'gitops',
) -> Dict[str, Any]:
    """Validate, diff, and optionally apply a policy manifest for a tenant.

    When dry_run=False, creates/updates policies atomically. When prune=True,
    orphaned policies are soft-disabled (enabled=False) rather than deleted.
    """
    from django.core.exceptions import ValidationError
    from django.db import transaction

    from zentinelle.models.policy import Policy
    from zentinelle.services.policy_engine import PolicyEngine

    desired = extract_manifest_policies(manifest)
    desired_by_name = {spec['name']: spec for spec in desired}

    existing_models = {
        p.name: p for p in Policy.objects.filter(tenant_id=tenant_id).order_by('name')
    }
    existing_by_name = {name: _policy_to_spec(p) for name, p in existing_models.items()}
    diff = compute_manifest_diff(existing_by_name, desired)

    if dry_run:
        return {
            'tenant_id': str(tenant_id),
            'dry_run': True,
            'prune': bool(prune),
            'applied': False,
            'diff': diff,
            'summary': {
                'created': len(diff['create']),
                'updated': len(diff['update']),
                'unchanged': len(diff['unchanged']),
                'pruned': sum(
                    1 for name in diff['orphan'] if existing_models[name].enabled
                ) if prune else 0,
                'orphans': len(diff['orphan']),
            },
        }

    pruned_count = 0
    try:
        with transaction.atomic():
            for spec in diff['create']:
                policy = Policy(
                    tenant_id=tenant_id,
                    name=spec['name'],
                    policy_type=spec['policy_type'],
                    enforcement=spec['enforcement'],
                    scope_type=spec['scope_type'],
                    priority=spec['priority'],
                    enabled=spec['enabled'],
                    config=copy.deepcopy(spec['config']),
                    description=spec['description'],
                )
                policy._changed_by = actor
                policy._change_summary = 'GitOps manifest apply (create)'
                policy.save()

            for entry in diff['update']:
                name = entry['name']
                spec = desired_by_name[name]
                policy = existing_models[name]
                policy.policy_type = spec['policy_type']
                policy.enforcement = spec['enforcement']
                policy.scope_type = spec['scope_type']
                policy.priority = spec['priority']
                policy.enabled = spec['enabled']
                policy.config = copy.deepcopy(spec['config'])
                policy.description = spec['description']
                policy._changed_by = actor
                policy._change_summary = 'GitOps manifest apply (update)'
                policy.save()

            if prune:
                for name in diff['orphan']:
                    orphan_policy = existing_models[name]
                    if orphan_policy.enabled:
                        orphan_policy.enabled = False
                        orphan_policy._changed_by = actor
                        orphan_policy._change_summary = 'GitOps manifest apply (prune)'
                        orphan_policy.save()
                        pruned_count += 1
    except ValidationError as exc:
        raise PolicyManifestError(str(exc)) from exc

    try:
        PolicyEngine().invalidate_cache(tenant_id)
    except Exception:
        pass

    return {
        'tenant_id': str(tenant_id),
        'dry_run': False,
        'prune': bool(prune),
        'applied': True,
        'diff': diff,
        'summary': {
            'created': len(diff['create']),
            'updated': len(diff['update']),
            'unchanged': len(diff['unchanged']),
            'pruned': pruned_count,
            'orphans': len(diff['orphan']),
        },
    }


def _evaluate_specs_for_scenario(
    engine,
    tenant_id: str,
    specs: List[Dict[str, Any]],
    action: str,
    context: Dict[str, Any],
    user_id: Optional[str],
) -> Dict[str, Any]:
    allowed = True
    reasons: List[str] = []
    warnings: List[str] = []
    evaluated: List[Dict[str, Any]] = []

    ordered_specs = sorted(specs, key=lambda s: (-int(s['priority']), s['name']))
    for spec in ordered_specs:
        if not spec.get('enabled', True) or spec.get('enforcement') == 'disabled':
            continue

        sim_policy = SimpleNamespace(
            id=f'sim:{spec["name"]}',
            tenant_id=tenant_id,
            name=spec['name'],
            policy_type=spec['policy_type'],
            enforcement=spec['enforcement'],
            scope_type=spec['scope_type'],
            priority=spec['priority'],
            enabled=spec['enabled'],
            config=copy.deepcopy(spec['config']),
            description=spec['description'],
            version=1,
        )

        evaluator = engine._get_evaluator(spec['policy_type'])
        try:
            res = evaluator.evaluate(
                sim_policy,
                action,
                user_id,
                copy.deepcopy(context),
                dry_run=True,
            )
            passed = bool(res.passed)
            message = res.message
            res_warnings = list(res.warnings or [])
        except Exception as exc:
            passed = False
            message = f'Policy evaluation error: {exc}'
            res_warnings = []

        evaluated.append({
            'name': spec['name'],
            'policy_type': spec['policy_type'],
            'enforcement': spec['enforcement'],
            'passed': passed,
            'message': message,
        })

        if not passed:
            if spec['enforcement'] == 'enforce':
                allowed = False
                reasons.append(f'{spec["name"]}: {message or "denied"}')
            else:
                warnings.append(f'[Audit] {spec["name"]}: {message or "violation"}')
        if res_warnings:
            warnings.extend(res_warnings)

    return {
        'allowed': allowed,
        'decision': 'allow' if allowed else 'deny',
        'reasons': reasons,
        'warnings': warnings,
        'policies_evaluated': evaluated,
    }


def simulate_policy_manifest(
    tenant_id: str,
    manifest: Dict[str, Any],
    scenarios: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Shadow-simulate scenarios against current tenant policies vs. candidate manifest.

    Never mutates the database.
    """
    from zentinelle.models.policy import Policy
    from zentinelle.services.policy_engine import PolicyEngine

    if not isinstance(scenarios, list):
        raise PolicyManifestError('"scenarios" must be a list of scenario objects.')

    candidate_specs = extract_manifest_policies(manifest)
    current_specs = [
        _policy_to_spec(p)
        for p in Policy.objects.filter(tenant_id=tenant_id).order_by('-priority', 'name')
    ]

    engine = PolicyEngine()
    results: List[Dict[str, Any]] = []
    changed_count = 0

    for idx, raw_scenario in enumerate(scenarios):
        if not isinstance(raw_scenario, dict):
            raise PolicyManifestError(f'Scenario at index {idx} must be an object/mapping.')

        action = raw_scenario.get('action')
        if not isinstance(action, str) or not action.strip():
            raise PolicyManifestError(
                f'Scenario at index {idx} requires a non-empty string "action".'
            )
        action = action.strip()

        raw_context = raw_scenario.get('context', {})
        if raw_context is None:
            raw_context = {}
        if not isinstance(raw_context, dict):
            raise PolicyManifestError(
                f'Scenario at index {idx}: "context" must be an object/mapping.'
            )

        agent_type = raw_scenario.get('agent_type', '')
        if agent_type is None:
            agent_type = ''
        if not isinstance(agent_type, str):
            raise PolicyManifestError(
                f'Scenario at index {idx}: "agent_type" must be a string.'
            )

        user_id = raw_scenario.get('user_id')
        if user_id is not None and not isinstance(user_id, str):
            raise PolicyManifestError(
                f'Scenario at index {idx}: "user_id" must be a string or null.'
            )

        eval_context = copy.deepcopy(raw_context)
        if agent_type and 'agent_type' not in eval_context:
            eval_context['agent_type'] = agent_type

        before = _evaluate_specs_for_scenario(
            engine, str(tenant_id), current_specs, action, eval_context, user_id
        )
        after = _evaluate_specs_for_scenario(
            engine, str(tenant_id), candidate_specs, action, eval_context, user_id
        )
        changed = (
            before['allowed'] != after['allowed']
            or before['reasons'] != after['reasons']
            or before['warnings'] != after['warnings']
        )
        if changed:
            changed_count += 1

        results.append({
            'scenario': {
                'action': action,
                'context': raw_context,
                'agent_type': agent_type,
            },
            'before': before,
            'after': after,
            'changed': changed,
        })

    return {
        'total_scenarios': len(results),
        'changed_count': changed_count,
        'results': results,
    }
