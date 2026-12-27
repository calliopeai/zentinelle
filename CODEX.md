# CODEX.md — Zentinelle

Technical reference for AI agents working in this repo lives in
**[`bootstrap.md`](./bootstrap.md)** and **[`memory.md`](./memory.md)**. Read both first.

For console IA and assistant architecture, also read
**[`docs/design/ui-overhaul-ia.md`](./docs/design/ui-overhaul-ia.md)** and
**[`docs/design/assistant-ag-ui.md`](./docs/design/assistant-ag-ui.md)**.

## Top-of-mind rules

1. **No rebases or force-pushes.** New commits only.
2. **No AI / co-author attribution** in commits or PR bodies.
3. **Strict multi-tenancy.** `tenant_id` is always an opaque string; zero external FKs; every query filters by `tenant_id`.
4. **Fail-closed enforcement.** Under `enforce`, errors deny; fallback never weakens enforcement.
5. **Unified 7-action model** (`log < alert < warn < steer < redact < require_approval < block`).
6. **Canonical provider slugs:** `openai`, `anthropic`, `google`, `bedrock` (normalize `aws_bedrock` → `bedrock`), `openrouter`.
7. **Strawberry GraphQL ordering:** Enums → InputTypes → ObjectTypes → Result/Connection → Query → Mutation.
8. **Storybook first** for all console screens in `frontend/ui/`.
9. **Do not push to remote** unless explicitly authorized.

## Pre-commit checklist

- Backend: `django.setup()`, `makemigrations --check --dry-run`, `pytest`, `flake8`, `isort --check-only .`
- Gateway: `cd gateway && go test -race ./...`
- Frontend: `cd frontend && npm run lint && npx tsc --noEmit && npm test`

Full conventions, architecture, and decisions in `bootstrap.md` and `memory.md`.
