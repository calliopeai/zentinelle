# AGENTS.md — Zentinelle

Generic shim for AI coding agents (covers tools that don't have their own `<TOOL>.md` shim). All shims point to **[`bootstrap.md`](./bootstrap.md)** and **[`memory.md`](./memory.md)** as the single source of truth.

Read `bootstrap.md` and `memory.md` first. For console IA and assistant architecture, also read **[`docs/design/ui-overhaul-ia.md`](./docs/design/ui-overhaul-ia.md)** and **[`docs/design/assistant-ag-ui.md`](./docs/design/assistant-ag-ui.md)**.

## Stack

- **Backend:** Django 6.1, DRF, Strawberry GraphQL, Temporal, PostgreSQL 16 (`zentinelle` schema), ClickHouse, Redis.
- **Gateway:** Zero-dependency Go LLM gateway (`gateway/`).
- **Frontend:** Next.js 16 App Router, React 19, Apollo Client, `@calliopelabs/ui` (Storybook-first).

## Top-of-mind rules

1. **No rebases or force-pushes.** New commits only.
2. **No AI / co-author attribution** in commits or PR bodies.
3. **Strict multi-tenancy.** `tenant_id` is always an opaque string; zero external FKs; every query filters by `tenant_id`.
4. **Fail-closed enforcement.** Evaluator/gateway errors deny under `enforce`; fallback never weakens enforcement.
5. **Unified 7-action model** (`log < alert < warn < steer < redact < require_approval < block`).
6. **Canonical provider slugs:** `openai`, `anthropic`, `google`, `bedrock` (normalize `aws_bedrock` → `bedrock`), `openrouter`.
7. **Strawberry GraphQL ordering:** Enums → InputTypes → ObjectTypes → Result/Connection → Query → Mutation.
8. **Storybook first:** Build pure screens in `frontend/ui/` with stories; `frontend/app/` routes only fetch and render.
9. **Managed-cloud-only features stay out of standalone core.** Internal wiring lives in gitignored `calliope.md`.
10. **Do not push to remote** unless explicitly authorized.

## Pre-commit checklist

- Backend: `django.setup()` check, `makemigrations --check --dry-run`, `pytest`, `flake8`, `isort --check-only .`
- Gateway: `cd gateway && go test -race ./...`
- Frontend: `cd frontend && npm run lint && npx tsc --noEmit && npm test`

Full conventions, architecture, and decisions in `bootstrap.md` and `memory.md`.
