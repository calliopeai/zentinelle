# Kubernetes Helm Blueprint

Deploy the complete Zentinelle platform on any Kubernetes 1.26+ cluster using the native Helm chart in [`charts/zentinelle/`](https://github.com/calliopeai/zentinelle/tree/main/charts/zentinelle).

## Architecture & Workloads

The chart deploys four stateless workloads wired to your external stateful services:

| Component | Image | Default Port | Role |
|---|---|---|---|
| **Backend** | `calliopeai/zentinelle-backend` | `8000` | Django / Gunicorn control plane API (`/api/zentinelle/v1/*`) |
| **Frontend** | `calliopeai/zentinelle-frontend` | `3002` | Next.js operator portal UI |
| **Gateway** | `calliopeai/zentinelle-gateway` | `8742` | Go runtime LLM & MCP policy enforcement proxy |
| **Worker** | `calliopeai/zentinelle-backend` | — | Temporal background worker (`python manage.py temporal_worker`) |

## Prerequisites

- Kubernetes `1.26+` and Helm `3.12+`
- External **PostgreSQL 15+**, **Redis 7+**, and **Temporal** server
- *(Optional)* **ClickHouse** for high-volume analytics (`clickhouse.enabled=true`)
- *(Optional)* **Prometheus Operator** (`monitoring.coreos.com/v1`) for `ServiceMonitor`
- *(Optional)* **KEDA** (`keda.sh/v1alpha1`) for event-driven worker autoscaling

## 1. Create a Production Secret

In production, manage credentials outside Helm values and reference them via `existingSecret` (which skips rendering `templates/secret.yaml`):

```bash
kubectl create namespace zentinelle

kubectl create secret generic zentinelle-secrets -n zentinelle \
  --from-literal=SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=ZENTINELLE_SECRET_KEY="$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" \
  --from-literal=ZENTINELLE_BOOTSTRAP_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DATABASE_URL="postgresql://zentinelle:password@postgres.internal:5432/zentinelle" \
  --from-literal=REDIS_URL="redis://redis.internal:6379/0" \
  --from-literal=ZENTINELLE_METRICS_TOKEN="$(openssl rand -hex 24)" \
  --from-literal=ZENTINELLE_GATEWAY_CREDENTIAL="sk_gateway_..."
```

If you enable ClickHouse, also include `CLICKHOUSE_PASSWORD` in the secret.

## 2. Configure `values.yaml` & Install

Create a production overrides file (`values-prod.yaml`):

```yaml
existingSecret: "zentinelle-secrets"

temporal:
  address: "temporal-frontend.temporal.svc:7233"

clickhouse:
  enabled: false
  host: "clickhouse.analytics.svc"
  port: 8123
  database: "zentinelle"
  user: "default"

config:
  authMode: "local"
  allowedHosts: "zentinelle.example.com"
  contentCaptureMode: "metadata"
  metricsPublic: false
  numProxies: "1"

ingress:
  enabled: true
  className: "nginx"
  hosts:
    - host: zentinelle.example.com
  tls:
    - secretName: zentinelle-tls
      hosts:
        - zentinelle.example.com

hpa:
  enabled: true
  backend:
    enabled: true
    minReplicas: 2
    maxReplicas: 10
    targetCPUUtilizationPercentage: 70
    targetMemoryUtilizationPercentage: 80
  gateway:
    enabled: true
    minReplicas: 2
    maxReplicas: 20
    targetCPUUtilizationPercentage: 70

keda:
  enabled: false
  pollingInterval: 30
  cooldownPeriod: 300
  worker:
    minReplicaCount: 1
    maxReplicaCount: 10
    triggers: []

serviceMonitor:
  enabled: true
  interval: 30s
  scrapeTimeout: 10s
  backend:
    enabled: true
    path: /api/zentinelle/v1/metrics
    useBearerTokenSecret: true
  gateway:
    enabled: true
    path: /metrics
```

Install or upgrade the release:

```bash
helm upgrade --install zentinelle ./charts/zentinelle \
  --namespace zentinelle \
  -f values-prod.yaml
```

### Hardened Security Contexts

All four workloads ship with non-root, read-only container security contexts enabled by default in `charts/zentinelle/values.yaml`:

- `podSecurityContext.runAsNonRoot: true` (UID/GID `1000` for backend/worker, `1001` for frontend, `65532` distroless nonroot for gateway)
- `securityContext.allowPrivilegeEscalation: false`
- `securityContext.readOnlyRootFilesystem: true`
- `securityContext.capabilities.drop: ["ALL"]`

### Prometheus `ServiceMonitor`

When `serviceMonitor.enabled=true`, the chart creates `monitoring.coreos.com/v1` `ServiceMonitor` resources for:

- **Backend**: scrapes `/api/zentinelle/v1/metrics` using `bearerTokenSecret` referencing `ZENTINELLE_METRICS_TOKEN` (`serviceMonitor.backend.useBearerTokenSecret: true`).
- **Gateway**: scrapes `/metrics` on the cluster-internal gateway service.

## 3. Bootstrap the First Admin (`ensure_admin`)

Run the idempotent `ensure_admin` management command inside a backend pod to create the initial operator account without overwriting existing passwords on re-runs:

```bash
# Option A: Generate a secure 24-character random password (prints once, flags rotation)
kubectl exec -n zentinelle deploy/zentinelle-backend -- \
  python manage.py ensure_admin \
    --username admin \
    --email admin@example.com \
    --generate-password

# Option B: Supply an explicit password (>= 12 characters, validated by Django)
kubectl exec -n zentinelle deploy/zentinelle-backend -- \
  python manage.py ensure_admin \
    --username admin \
    --email admin@example.com \
    --password "$ADMIN_PASSWORD"
```

Useful flags:

- `--tenant-id <id>` (or `ZENTINELLE_DEFAULT_TENANT_ID`) — tenant attribution for the `AuditLog` entry.
- `--reset-password` — explicitly rotate an existing admin's password.
- Generated passwords set a rotation flag; operators can rotate their password via `POST /api/zentinelle/v1/auth/change-password`.

## 4. Complete the `/onboarding` Setup Wizard

Sign in at `https://zentinelle.example.com` and open **`/onboarding`** to walk through the 5-question setup wizard (`frontend/app/onboarding/page.tsx`):

1. **Compliance pack**: Select a baseline framework pack (activated via `activateCompliancePack`).
2. **Allowed LLM providers**: Choose which upstream model providers your organization permits.
3. **Monthly budget & downgrade policy**: Set `monthly_budget_usd`, `alert_threshold_percent`, and whether to enable budget-aware `auto_downgrade` vs. a hard limit.
4. **PII handling mode**: Configure `pii_mode` for content inspection and redaction.
5. **Tool approval mode**: Set `tool_approval_mode` for human-in-the-loop oversight.

Submitting the wizard activates the selected compliance pack and creates an organization-scoped `budget_limit` policy in enforcement mode.

## Verify Health & Uninstall

```bash
kubectl get pods -n zentinelle
kubectl exec -n zentinelle deploy/zentinelle-backend -- \
  curl -fsS http://127.0.0.1:8000/api/zentinelle/v1/ready

# Remove the Helm release (external Postgres/Redis data is preserved)
helm uninstall zentinelle -n zentinelle
```

## Related

- [Install by blueprint (AWS)](index.md) — AWS ECS, Astrolift, and full-stack Terraform blueprints
- [Quick Start](../getting-started.md) — Local Docker Compose setup
- [Scale-Out Architecture](../scale-out.md) — Temporal, ClickHouse, and multi-cluster gateway draining
- [Observability, OTLP & SIEM](../guides/observability-otlp.md) — Prometheus metrics and SIEM export
