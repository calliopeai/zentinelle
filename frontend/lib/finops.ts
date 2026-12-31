import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

export type BurnRateStatus = "healthy" | "warning" | "critical";

export interface BurnRateForecast {
  period_days: number;
  monthly_budget_usd: number | null;
  total_spend_usd: number;
  avg_daily_spend_usd: number;
  projected_30d_spend_usd: number;
  trend_pct: number;
  days_until_budget_exhausted: number | null;
  status: BurnRateStatus;
}

export type OptimizationInsightType =
  | "prompt_cache_opportunity"
  | "model_downgrade_candidate"
  | "low_efficiency_volume";

export interface FinOpsOptimizationInsight {
  type: OptimizationInsightType;
  severity: "high" | "medium";
  provider: string;
  model: string;
  title: string;
  recommendation: string;
  current_cost_usd: number;
  estimated_savings_usd: number;
  metrics: Record<string, number>;
}

export interface FinOpsDailyCost {
  date: string;
  cost_usd: number;
}

export interface FinOpsModelBreakdownRow {
  provider: string;
  model: string;
  tokens: number;
  cached_tokens: number;
  cost_usd: number;
  requests: number;
}

export interface FinOpsInsightsPayload {
  tenant_id: string;
  window_days: number;
  burn_rate_forecast: BurnRateForecast;
  optimization_insights: FinOpsOptimizationInsight[];
  total_estimated_savings_usd: number;
  daily_costs: FinOpsDailyCost[];
  model_breakdown: FinOpsModelBreakdownRow[];
}

export interface IngestMeteringPayload {
  tenant_id: string;
  window_days: number;
  retention_tier: string;
  total_data_points: number;
  data_points_per_day: number;
  estimated_bytes: number;
  gb_per_day: number;
  breakdown: {
    events: number;
    usage_metrics: number;
  };
}

export interface FocusExportJsonPayload {
  spec: string;
  window_days: number;
  count: number;
  columns: string[];
  rows: Array<Record<string, unknown>>;
}

async function fetchJson<T>(path: string): Promise<T> {
  const response = await authenticatedFetch(`${API_URL}${path}`, {
    headers: { Accept: "application/json" },
  });
  const body = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;
  if (!response.ok) {
    const message = body.detail ?? body.error ?? `HTTP ${response.status}`;
    throw new Error(typeof message === "string" ? message : "Request failed");
  }
  return body as T;
}

export function fetchFinOpsInsights(
  windowDays = 30,
): Promise<FinOpsInsightsPayload> {
  return fetchJson<FinOpsInsightsPayload>(
    `/finops/insights?window_days=${encodeURIComponent(String(windowDays))}`,
  );
}

export function fetchIngestMetering(
  windowDays = 30,
): Promise<IngestMeteringPayload> {
  return fetchJson<IngestMeteringPayload>(
    `/finops/metering?window_days=${encodeURIComponent(String(windowDays))}`,
  );
}

export function fetchFocusJson(
  windowDays = 30,
): Promise<FocusExportJsonPayload> {
  return fetchJson<FocusExportJsonPayload>(
    `/finops/focus?format=json&window_days=${encodeURIComponent(String(windowDays))}`,
  );
}

export async function downloadFocusExport(
  format: "csv" | "json",
  windowDays = 30,
): Promise<void> {
  const url = `${API_URL}/finops/focus?format=${encodeURIComponent(format)}&window_days=${encodeURIComponent(String(windowDays))}`;
  const response = await authenticatedFetch(url, {
    headers: {
      Accept: format === "csv" ? "text/csv" : "application/json",
    },
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as Record<
      string,
      unknown
    >;
    const message = body.detail ?? body.error ?? `HTTP ${response.status}`;
    throw new Error(typeof message === "string" ? message : "Export failed");
  }
  const text = await response.text();
  const mime =
    format === "csv"
      ? "text/csv;charset=utf-8"
      : "application/json;charset=utf-8";
  const filename =
    format === "csv"
      ? `zentinelle-focus-1.1-${windowDays}d.csv`
      : `zentinelle-focus-1.1-${windowDays}d.json`;
  const blob = new Blob([text], { type: mime });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}
