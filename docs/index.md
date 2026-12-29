
# Zentinelle

**Governance, Risk, and Compliance for AI agents.**

Zentinelle sits between your AI agents and their LLM providers, enforcing policies, scanning content, logging activity, and giving you a real-time GRC portal — without modifying agent code.

!!! success "v1.3.0 — MIT Open Core"
    GRC, Observability & FinOps · 24 policy evaluators · Go LLM Gateway · 5 SDK languages · 16 framework plugins · MIT Licensed

## How it works

```
Your Agent  ──►  Zentinelle  ──►  LLM Provider
               (policy check)    (Anthropic, OpenAI, Google,
               (content scan)     Bedrock, Mistral, Groq, Cerebras,
               (audit log)        Together, Fireworks, Ollama, ...)
               (usage tracking)
```

Three integration modes:

| Mode | How | Best for |
|------|-----|----------|
| **Hooks** | PreToolUse/PostToolUse intercepts | Claude Code, Gemini CLI |
| **Django proxy** | Transparent HTTP proxy with policy enforcement | Any agent — simple deployment |
| **Go gateway** | High-performance sidecar with credential injection | Enterprise — scales independently |

## Why Zentinelle?

- **Open source** (MIT) — derisks legal friction for enterprise procurement
- **24 policy evaluators** out of the box covering rate limits, tool permissions, model restrictions, network controls, content scanning, and more
- **Real GRC framework mapping** — SOC2, GDPR, HIPAA, EU AI Act, NIST AI RMF
- **Multi-tenant from day one** — isolated by `tenant_id` at every layer
- **Built-in AI assistant** — chat with Zentinelle to explain policies, suggest configs, summarize compliance status
- **Encrypted-at-rest LLM credentials** — Fernet-encrypted provider keys, never log plaintext
- **Live model discovery** — auto-populates from provider /models APIs, stays current as new models ship

## Quick links

**Get started**

- [Quick Start](getting-started.md) — Docker compose up in 5 minutes
- [Kubernetes Helm Blueprint](install/kubernetes-helm.md) — Native Helm chart, HPA/KEDA, ServiceMonitor & `/onboarding`
- [Install Blueprints (AWS)](install/index.md) — AWS ECS, Astrolift & full-stack deployment guides
- [Tech Stack](tech-stack.md)

**Guides**

- [Active FinOps & Token Metering](guides/finops.md) — Prompt-cache pricing, model downgrade, failover & FOCUS 1.1 export
- [Observability, OTLP & SIEM](guides/observability-otlp.md) — OTLP traces, `/traces` waterfall, loop detection, SIEM & Prometheus
- [MCP Governance & Proxy](guides/mcp-governance.md) — Native Go `/mcp/<server>` proxy, manifest pinning, output DLP & `zentinelle-mcp`
- [Agent Effectiveness & Assertions](guides/agent-effectiveness.md) — Deterministic contract assertions, scorecards & SDK integration

**Reference**

- [Dependable Controls](dependable-controls.md) — enforcement, tenancy, audit & lifecycle guarantees
- [Agent Host Protocol](agent-host.md) — AHP approvals, hooks & OTLP traces
- [MITRE ATLAS Guardrails](atlas-guardrails.md) — threat & control evidence mapping
- [Scale-Out Architecture](scale-out.md) — Temporal, ClickHouse & multi-cluster gateway
- [SDKs & Plugins](https://github.com/calliopeai/zentinelle-sdk) — Python, TypeScript, Go, Java, C# + 16 plugins

**Project**

- [Knowledge Graph](knowledge-graph.md) — codebase architecture map
- [Methodology](primer.md)
- [Contributing](contributing.md)
