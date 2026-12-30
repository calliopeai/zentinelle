"""MIT Core vs. Enterprise extension seam and capability discovery (Spec 45 D5).

Zentinelle Core (MIT) runs 100% standalone with zero hard imports of any
commercial package. Optional commercial extensions (such as
``zentinelle-enterprise``) register themselves via standard Python package
entry points under the ``zentinelle.extensions`` group:

.. code-block:: toml

    [project.entry-points."zentinelle.extensions"]
    enterprise = "zentinelle_enterprise.plugin:register"

Broken or incompatible plugins are caught and logged so MIT Core never
crashes on extension load failures.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

EXTENSION_ENTRY_POINT_GROUP = 'zentinelle.extensions'

MIT_CORE_CAPABILITIES: frozenset[str] = frozenset({
    'core.ahp_approvals_chatops',
    'core.compliance_packs',
    'core.cyclonedx_ai_bom',
    'core.effectiveness_scoring',
    'core.focus_1_1_export',
    'core.gateway_multi_provider_failover',
    'core.gdpr_dsar',
    'core.loop_detection',
    'core.mcp_proxy',
    'core.otlp_tracing',
    'core.policy_engine',
    'core.policy_gitops',
    'core.prometheus_metrics',
    'core.worm_checkpoints',
})

ENTERPRISE_CAPABILITY_KEYS: frozenset[str] = frozenset({
    'enterprise.commercial_ingest_billing',
    'enterprise.custom_kms_worm_anchoring',
    'enterprise.mfa_enforcement',
    'enterprise.multi_tenant_membership',
    'enterprise.red_teaming_suite',
    'enterprise.saml_scim',
    'enterprise.workload_attestation',
})


@dataclass(frozen=True)
class ExtensionDescriptor:
    """Descriptor returned by a registered ``zentinelle.extensions`` plugin."""

    name: str
    version: str
    edition: str = 'core'
    capabilities: tuple[str, ...] = ()
    hooks: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable metadata exposed via the capabilities API."""
        return {
            'name': self.name,
            'version': self.version,
            'edition': self.edition,
            'capabilities': list(self.capabilities),
        }


def _normalize_capabilities(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        cleaned = raw.strip()
        return (cleaned,) if cleaned else ()
    if not isinstance(raw, Iterable):
        raise TypeError('capabilities must be an iterable of strings')
    normalized: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TypeError(f'capability must be a string, got {type(item).__name__}')
        cleaned = item.strip()
        if cleaned and cleaned not in normalized:
            normalized.append(cleaned)
    return tuple(normalized)


def _coerce_descriptor(raw: Any, fallback_name: str) -> ExtensionDescriptor:
    if isinstance(raw, ExtensionDescriptor):
        return ExtensionDescriptor(
            name=str(raw.name or fallback_name),
            version=str(raw.version or '0.0.0'),
            edition=str(raw.edition or 'core').strip().lower() or 'core',
            capabilities=_normalize_capabilities(raw.capabilities),
            hooks=dict(raw.hooks) if raw.hooks else {},
        )

    if isinstance(raw, dict):
        name = str(raw.get('name') or fallback_name)
        version = str(raw.get('version') or '0.0.0')
        edition = str(raw.get('edition') or 'core').strip().lower() or 'core'
        capabilities = _normalize_capabilities(raw.get('capabilities', ()))
        hooks_raw = raw.get('hooks') or {}
        if not isinstance(hooks_raw, dict):
            raise TypeError('hooks must be a mapping')
        return ExtensionDescriptor(
            name=name,
            version=version,
            edition=edition,
            capabilities=capabilities,
            hooks=dict(hooks_raw),
        )

    raise TypeError(
        f'Extension entry point {fallback_name!r} returned unsupported type '
        f'{type(raw).__name__}; expected ExtensionDescriptor or dict.'
    )


def _default_entry_point_loader() -> Iterable[Any]:
    return metadata.entry_points(group=EXTENSION_ENTRY_POINT_GROUP)


def discover_extensions(
    *,
    entry_point_loader: Callable[[], Iterable[Any]] | None = None,
) -> list[ExtensionDescriptor]:
    """Discover and safely load all ``zentinelle.extensions`` entry points.

    Any exception raised while enumerating, importing, or invoking a plugin is
    logged and isolated so MIT Core continues operating normally.
    """
    loader = entry_point_loader or _default_entry_point_loader
    try:
        entry_points = list(loader())
    except Exception:
        logger.warning(
            'Failed to enumerate %s entry points; falling back to MIT Core.',
            EXTENSION_ENTRY_POINT_GROUP,
            exc_info=True,
        )
        return []

    descriptors: list[ExtensionDescriptor] = []
    for ep in entry_points:
        ep_name = getattr(ep, 'name', repr(ep))
        try:
            loaded = ep.load()
            result = loaded() if callable(loaded) else loaded
            if isinstance(result, (list, tuple)):
                for item in result:
                    descriptors.append(_coerce_descriptor(item, ep_name))
            else:
                descriptors.append(_coerce_descriptor(result, ep_name))
        except Exception:
            logger.warning(
                'Failed to load Zentinelle extension entry point %r; skipping.',
                ep_name,
                exc_info=True,
            )
    return descriptors


def is_enterprise_capability(capability: str) -> bool:
    """Return True if *capability* requires an Enterprise extension plugin."""
    if not capability:
        return False
    cleaned = capability.strip()
    return (
        cleaned == '*'
        or cleaned in ENTERPRISE_CAPABILITY_KEYS
        or cleaned.startswith('enterprise.')
    )


def _extension_grants_capability(ext: ExtensionDescriptor, capability: str) -> bool:
    """Return True if *ext* is allowed to grant *capability*.

    Wildcard ``*`` is never a valid capability. Enterprise capabilities may
    only be granted by extensions declaring ``edition == 'enterprise'``.
    """
    if not capability or capability == '*':
        return False
    if is_enterprise_capability(capability) and ext.edition != 'enterprise':
        return False
    return capability in ext.capabilities


def get_edition_info(
    *,
    extensions: Iterable[ExtensionDescriptor] | None = None,
) -> dict[str, Any]:
    """Return active edition, merged capability list, and loaded extensions."""
    resolved = list(discover_extensions() if extensions is None else extensions)
    is_enterprise = any(ext.edition == 'enterprise' for ext in resolved)
    capabilities: set[str] = set(MIT_CORE_CAPABILITIES)
    for ext in resolved:
        for cap in ext.capabilities:
            if _extension_grants_capability(ext, cap):
                capabilities.add(cap)

    return {
        'edition': 'enterprise' if is_enterprise else 'core',
        'capabilities': sorted(capabilities),
        'extensions': [ext.to_public_dict() for ext in resolved],
    }


def has_capability(
    capability: str,
    *,
    extensions: Iterable[ExtensionDescriptor] | None = None,
) -> bool:
    """Return True if *capability* is provided by MIT Core or a loaded extension."""
    if not capability or capability == '*':
        return False
    if capability in MIT_CORE_CAPABILITIES:
        return True
    resolved = discover_extensions() if extensions is None else extensions
    return any(_extension_grants_capability(ext, capability) for ext in resolved)


def filter_capabilities(
    features: Iterable[str],
    *,
    extensions: Iterable[ExtensionDescriptor] | None = None,
) -> list[str]:
    """Filter a feature list against the ``zentinelle.extensions`` seam.

    ``zentinelle.extensions`` is the single source of truth for Enterprise
    capabilities. Legacy license records or config dictionaries must never
    fail-open by granting ``enterprise.*`` capabilities or wildcard ``*``
    when no matching Enterprise extension plugin is registered.
    """
    resolved = list(discover_extensions() if extensions is None else extensions)
    filtered: list[str] = []
    for raw in features:
        if not isinstance(raw, str):
            continue
        cap = raw.strip()
        if not cap or cap == '*':
            continue
        if is_enterprise_capability(cap) and not has_capability(cap, extensions=resolved):
            continue
        if cap not in filtered:
            filtered.append(cap)
    return filtered
