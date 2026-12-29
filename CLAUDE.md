# CLAUDE.md — Zentinelle

Technical reference for AI agents working in this repo lives in
**[`bootstrap.md`](./bootstrap.md)** and **[`memory.md`](./memory.md)**. Read both first.

For console IA and assistant architecture, also read
**[`docs/design/ui-overhaul-ia.md`](./docs/design/ui-overhaul-ia.md)** and
**[`docs/design/assistant-ag-ui.md`](./docs/design/assistant-ag-ui.md)**.

## Top-of-mind rules

These also live in `bootstrap.md` and `memory.md`; surfacing here so a quick-glance agent sees them:

1. **No rebases or force-pushes.** New commits only. No `git rebase`, no `--amend`.
2. **No AI / co-author attribution** in commits or PR bodies.
3. **Strict multi-tenancy.** `tenant_id` is always an opaque string. Never add foreign keys to external models; never query any model without a `tenant_id` filter.
4. **Fail-closed enforcement.** Under `enforce`, evaluator/gateway errors deny; fallback never weakens enforcement (`#396`).
5. **Unified 7-action model.** `log < alert < warn < steer < redact < require_approval < block` (with 5 block levels). Audit mode is a ceiling (`log`/`alert` only). `redact` denies on `/evaluate` until in-place redaction lands in `#582`.
6. **Canonical provider slugs.** `openai`, `anthropic`, `google`, `bedrock` (`aws_bedrock` normalized to `bedrock`), `openrouter`. Never forward client-supplied provider keys from the Go gateway (`#380`).
7. **Strawberry GraphQL type ordering.** Define Enums → InputTypes → ObjectTypes → Result/Connection types → Query → Mutation. Keep imports at top of resolver bodies.
8. **Storybook first.** Every console screen/component lives in `frontend/ui/` with a Storybook story and WCAG A/AA a11y test; `frontend/app/` routes only fetch data and render a screen.
9. **Managed-cloud-only features stay out of standalone core.** Internal Calliope AI wiring lives in gitignored `calliope.md`.
10. **Do not push to remote** unless the user explicitly authorizes it.

## Pre-commit checklist

Run in order — stop and fix any failure before committing:

```bash
# Backend (Django 6.1 + Strawberry + Temporal)
cd backend && python -c "import django, os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings'); django.setup()"
cd backend && python manage.py makemigrations --check --dry-run
cd backend && pytest
cd backend && flake8 && isort --check-only .

# Go Gateway
cd gateway && go test -race ./...

# Frontend (Next.js 16 + React 19 + @calliopelabs/ui)
cd frontend && npm run lint && npx tsc --noEmit && npm test
```

For everything else, see `bootstrap.md` and `memory.md`.
