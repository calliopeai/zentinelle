# MIT Core vs. Enterprise Edition Split & Extension Seam

This document defines the authoritative feature split between **Zentinelle MIT Core** (`zentinelle`) and the commercial **`zentinelle-enterprise`** extension package, together with the runtime plugin seam introduced in Spec 45 D5 (`#555`, `#594`).

## Design Principles

1. **Zero-Coupling Standalone Core**: MIT Core runs completely standalone without importing, installing, or configuring `zentinelle-enterprise`. No commercial code paths or hard dependencies exist in the open-source repository.
2. **Entry-Point Extension Seam**: Commercial capabilities attach through standard Python `importlib.metadata` entry points under the `zentinelle.extensions` group.
3. **Fault Isolation**: Extension discovery catches and logs any broken, mismatched, or failing plugin without degrading MIT Core startup or request handling.
4. **No Schema Coupling**: The extension seam adds zero Django migrations to MIT Core.

---

## Feature Split Matrix

| Domain | MIT Core (`zentinelle`) | Enterprise (`zentinelle-enterprise`) | Capability Slug(s) |
| --- | --- | --- | --- |
| **Policy & Governance** | Full policy engine, evaluation, containment, delegation tokens, policy history & diff | — | `core.policy_engine` |
| **Policy GitOps** | Policy-as-Code YAML/JSON manifests, diff, apply, shadow simulator | — | `core.policy_gitops` |
| **Compliance Packs** | Built-in regulatory & security compliance packs (EU AI Act, NIST, OWASP, ATLAS, BROCS) | — | `core.compliance_packs` |
| **Observability & Tracing** | OTLP trace ingest & explorer, SIEM event export | — | `core.otlp_tracing` |
| **Effectiveness & Loop Guard** | Fleet/agent effectiveness scoring, functional assertions, runaway loop detection | — | `core.effectiveness_scoring`, `core.loop_detection` |
| **FinOps & Cost** | Budgets, showback, FOCUS 1.1 CSV/JSON export | Commercial ingest metering & billing pipelines | `core.focus_1_1_export` / `enterprise.commercial_ingest_billing` |
| **AI Supply Chain** | Live CycloneDX 1.6 AI-BOM export | — | `core.cyclonedx_ai_bom` |
| **Audit Integrity & Privacy** | Hash-chained audit log, WORM checkpoints, GDPR DSAR subject export | Customer-managed KMS (AWS/GCP/Azure/HSM) WORM anchoring | `core.worm_checkpoints`, `core.gdpr_dsar` / `enterprise.custom_kms_worm_anchoring` |
| **Gateway & Proxy** | Go AI Gateway (multi-provider routing + failover), Go MCP Proxy | — | `core.gateway_multi_provider_failover`, `core.mcp_proxy` |
| **Metrics & Ops** | Prometheus `/metrics`, health/ready probes, Helm chart | — | `core.prometheus_metrics` |
| **Human-in-the-Loop** | AHP held-action approvals, quorum evaluation, ChatOps preview/webhooks | — | `core.ahp_approvals_chatops` |
| **Identity & Access** | Local portal auth, OIDC SSO, RBAC (`admin`, `operator`, `viewer`), API & service keys | SAML 2.0 + SCIM directory sync, enforced MFA policies, multi-tenant org membership | `enterprise.saml_scim`, `enterprise.mfa_enforcement`, `enterprise.multi_tenant_membership` |
| **Workload Trust** | Agent API keys & enrollment codes | SPIFFE/SPIRE & hardware/cloud workload attestation | `enterprise.workload_attestation` |
| **Adversarial Assurance** | Guardrail scanning & incident management | Automated red-teaming & adversarial evaluation suite | `enterprise.red_teaming_suite` |

---

## Extension Seam Contract (`zentinelle.extensions`)

Extension packages advertise themselves in `pyproject.toml` under the `zentinelle.extensions` entry-point group:

```toml
[project.entry-points."zentinelle.extensions"]
enterprise = "zentinelle_enterprise.plugin:register"
```

The entry point must resolve to either an `ExtensionDescriptor`, a `dict` with matching keys, or a zero-argument callable returning one (or a list/tuple of descriptors):

```python
from zentinelle.extensions import ExtensionDescriptor


def register() -> ExtensionDescriptor:
    return ExtensionDescriptor(
        name="zentinelle-enterprise",
        version="1.0.0",
        edition="enterprise",
        capabilities=(
            "enterprise.saml_scim",
            "enterprise.multi_tenant_membership",
            "enterprise.mfa_enforcement",
            "enterprise.workload_attestation",
            "enterprise.custom_kms_worm_anchoring",
            "enterprise.commercial_ingest_billing",
            "enterprise.red_teaming_suite",
        ),
        hooks={},
    )
```

### Python Helpers (`backend/zentinelle/extensions.py`)

- `discover_extensions(*, entry_point_loader=None) -> list[ExtensionDescriptor]`: Safely enumerates and loads registered extensions, logging and skipping any broken plugin.
- `get_edition_info(*, extensions=None) -> dict`: Returns the active edition (`"enterprise"` if any loaded extension declares `edition == "enterprise"`, otherwise `"core"`), sorted union of MIT Core and extension capabilities, and public metadata for each loaded extension.
- `has_capability(capability: str, *, extensions=None) -> bool`: Runtime feature-check helper for UI/API consumers and optional extension hooks.

---

## Capability Discovery API

`GET /api/zentinelle/v1/capabilities`

- **Authentication**: Portal session (`PORTAL_AUTH`) or `ZentinelleServiceKeyAuthentication`.
- **Authorization**: Readable by all authenticated portal roles (including `viewer`) and active service keys.

### Example Response (MIT Core)

```json
{
  "edition": "core",
  "capabilities": [
    "core.ahp_approvals_chatops",
    "core.compliance_packs",
    "core.cyclonedx_ai_bom",
    "core.effectiveness_scoring",
    "core.focus_1_1_export",
    "core.gateway_multi_provider_failover",
    "core.gdpr_dsar",
    "core.loop_detection",
    "core.mcp_proxy",
    "core.otlp_tracing",
    "core.policy_engine",
    "core.policy_gitops",
    "core.prometheus_metrics",
    "core.worm_checkpoints"
  ],
  "extensions": []
}
```

### Example Response (With `zentinelle-enterprise` Installed)

```json
{
  "edition": "enterprise",
  "capabilities": [
    "core.ahp_approvals_chatops",
    "...",
    "enterprise.commercial_ingest_billing",
    "enterprise.custom_kms_worm_anchoring",
    "enterprise.mfa_enforcement",
    "enterprise.multi_tenant_membership",
    "enterprise.red_teaming_suite",
    "enterprise.saml_scim",
    "enterprise.workload_attestation"
  ],
  "extensions": [
    {
      "name": "zentinelle-enterprise",
      "version": "1.0.0",
      "edition": "enterprise",
      "capabilities": [
        "enterprise.saml_scim",
        "enterprise.multi_tenant_membership",
        "enterprise.mfa_enforcement",
        "enterprise.workload_attestation",
        "enterprise.custom_kms_worm_anchoring",
        "enterprise.commercial_ingest_billing",
        "enterprise.red_teaming_suite"
      ]
    }
  ]
}
```
