# Zentinelle Helm Chart

Native Kubernetes Helm chart for deploying the **Zentinelle** AI Agent Governance, Risk, and Compliance (GRC) platform:

- **Backend** (`zentinelle-backend`): Django/Gunicorn control plane API with Prometheus `/api/zentinelle/v1/metrics`
- **Frontend** (`zentinelle-frontend`): Next.js operator portal UI
- **Gateway** (`zentinelle-gateway`): Go runtime LLM & tool policy enforcement proxy
- **Worker** (`zentinelle-backend`): Temporal background workflow worker

## Prerequisites

- Kubernetes 1.26+
- Helm 3.12+
- External PostgreSQL 15+, Redis 7+, and Temporal server
- (Optional) Prometheus Operator (`monitoring.coreos.com/v1`) for `ServiceMonitor`
- (Optional) KEDA (`keda.sh/v1alpha1`) for event-driven worker autoscaling

## Quickstart

### 1. Create a production Secret (recommended)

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

### 2. Install the Chart

```bash
helm upgrade --install zentinelle ./charts/zentinelle \
  --namespace zentinelle \
  --set existingSecret=zentinelle-secrets \
  --set config.allowedHosts="zentinelle.example.com" \
  --set ingress.enabled=true \
  --set ingress.hosts[0].host="zentinelle.example.com" \
  --set hpa.enabled=true \
  --set serviceMonitor.enabled=true
```

## Prometheus Monitoring

The backend exposes Prometheus 0.0.4 text metrics at `GET /api/zentinelle/v1/metrics` (secure by default; requires `ZENTINELLE_METRICS_TOKEN` bearer auth, a platform service key, or portal session unless `config.metricsPublic=true`).

When `serviceMonitor.enabled=true`, this chart creates `ServiceMonitor` resources for both the backend (using `bearerTokenSecret` referencing `ZENTINELLE_METRICS_TOKEN`) and the runtime gateway (`/metrics`).

## Key Values

| Value | Default | Description |
|-------|---------|-------------|
| `existingSecret` | `""` | Name of an existing Secret; skips rendering `secret.yaml` when set |
| `postgresql.url` | `postgresql://...` | External PostgreSQL URL (used when `existingSecret` is empty) |
| `redis.url` | `redis://redis:6379/0` | External Redis URL (used when `existingSecret` is empty) |
| `temporal.address` | `temporal:7233` | Temporal gRPC server address |
| `clickhouse.enabled` | `false` | Enable optional ClickHouse analytics configuration |
| `config.metricsPublic` | `false` | Allow unauthenticated `/api/zentinelle/v1/metrics` scrapes |
| `hpa.enabled` | `false` | Enable `autoscaling/v2` HorizontalPodAutoscalers |
| `keda.enabled` | `false` | Enable `keda.sh/v1alpha1` ScaledObject for worker scaling |
| `serviceMonitor.enabled` | `false` | Enable Prometheus Operator `ServiceMonitor` resources |
| `ingress.enabled` | `false` | Enable Kubernetes Ingress |

## Uninstall

```bash
helm uninstall zentinelle -n zentinelle
```
