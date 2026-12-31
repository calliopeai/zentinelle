"use client";

import {
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageFrame,
  Panel,
  Section,
  Segmented,
  Stat,
  StatGrid,
  StatusBadge,
  Tag,
} from "@calliopelabs/ui";
import {
  AlertTriangleIcon,
  DownloadIcon,
  FileJsonIcon,
  LockIcon,
  RefreshCwIcon,
  SparklesIcon,
  TrendingUpIcon,
} from "lucide-react";
import * as React from "react";

import type {
  BurnRateStatus,
  FinOpsInsightsPayload,
  FinOpsOptimizationInsight,
  IngestMeteringPayload,
  OptimizationInsightType,
} from "@/lib/finops";
import { canViewFinOps } from "@/ui/product";
import { formatCompact, formatUsd } from "../../shared/figures";

export interface FinOpsInsightsScreenProps {
  capabilities: readonly string[];
  windowDays: number;
  onWindowDaysChange: (days: number) => void;
  insights: FinOpsInsightsPayload | null;
  metering?: IngestMeteringPayload | null;
  loading?: boolean;
  error?: { message: string } | null;
  exporting?: "csv" | "json" | null;
  exportError?: string | null;
  onRefresh?: () => void;
  onExportFocus?: (format: "csv" | "json") => Promise<void> | void;
}

const WINDOW_OPTIONS: readonly { value: string; label: string }[] = [
  { value: "7", label: "7d" },
  { value: "30", label: "30d" },
  { value: "90", label: "90d" },
  { value: "365", label: "365d" },
];

function statusTone(status: BurnRateStatus): "ok" | "warn" | "error" {
  if (status === "critical") return "error";
  if (status === "warning") return "warn";
  return "ok";
}

function statusLabel(status: BurnRateStatus): string {
  if (status === "critical") return "Critical burn";
  if (status === "warning") return "Elevated burn";
  return "Healthy runway";
}

function insightTypeLabel(type: OptimizationInsightType): string {
  if (type === "model_downgrade_candidate") return "Model downgrade";
  if (type === "prompt_cache_opportunity") return "Prompt caching";
  return "Context efficiency";
}

function formatRunway(
  days: number | null,
  monthlyBudget: number | null,
): string {
  if (monthlyBudget === null || monthlyBudget <= 0) {
    return "No budget cap";
  }
  if (days === null) {
    return "No spend yet";
  }
  if (days <= 0) {
    return "Budget exhausted";
  }
  return `${days.toFixed(1)} days`;
}

function InsightCard({ insight }: { insight: FinOpsOptimizationInsight }) {
  return (
    <Panel className="space-y-2.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge tone={insight.severity === "high" ? "error" : "warn"}>
              {insight.severity === "high" ? "High impact" : "Medium impact"}
            </StatusBadge>
            <Tag>{insightTypeLabel(insight.type)}</Tag>
            <span className="font-mono text-xs text-muted-foreground">
              {insight.provider} / {insight.model}
            </span>
          </div>
          <h3 className="text-sm font-semibold">{insight.title}</h3>
        </div>
        <div className="text-right">
          <div className="text-xs text-muted-foreground">Est. savings</div>
          <div className="font-mono text-sm font-semibold text-emerald-600 dark:text-emerald-400">
            {formatUsd(insight.estimated_savings_usd)}
          </div>
          <div className="text-xs text-muted-foreground">
            of {formatUsd(insight.current_cost_usd)} spend
          </div>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">{insight.recommendation}</p>
    </Panel>
  );
}

/**
 * FOCUS 1.1 FinOps Burn-Rate Forecasting, Budget Runway & Optimization Insights.
 * Respects `canViewFinOps` from `frontend/ui/product.ts`.
 */
export function FinOpsInsightsScreen({
  capabilities,
  windowDays,
  onWindowDaysChange,
  insights,
  metering,
  loading,
  error,
  exporting = null,
  exportError = null,
  onRefresh,
  onExportFocus,
}: FinOpsInsightsScreenProps) {
  const allowed = canViewFinOps(capabilities);

  if (!allowed) {
    return (
      <PageFrame
        crumbs={[
          { label: "Models & usage", href: "/usage" },
          { label: "FinOps Insights" },
        ]}
        title="FinOps Insights & FOCUS 1.1"
        description="Projected monthly burn rate, budget runway, optimization recommendations, and FOCUS 1.1 billing exports."
      >
        <Panel className="flex items-start gap-3">
          <LockIcon className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
          <div className="space-y-1">
            <h2 className="text-sm font-semibold">FinOps access required</h2>
            <p className="text-sm text-muted-foreground">
              Viewing burn-rate forecasts and exporting FOCUS 1.1 billing data
              requires the <code>view_finops</code> capability (FinOps Analyst,
              Operator, or Admin role).
            </p>
          </div>
        </Panel>
      </PageFrame>
    );
  }

  const forecast = insights?.burn_rate_forecast ?? null;

  return (
    <PageFrame
      crumbs={[
        { label: "Models & usage", href: "/usage" },
        { label: "FinOps Insights" },
      ]}
      title="FinOps Insights & FOCUS 1.1"
      description="Projected 30-day burn rate, budget runway, model-downgrade and prompt-caching savings recommendations, and FOCUS 1.1 exports."
      filters={
        <Segmented
          label="Forecast window"
          value={String(windowDays)}
          options={WINDOW_OPTIONS}
          onValueChange={(value) => onWindowDaysChange(Number(value))}
        />
      }
      primaryAction={
        <div className="flex flex-wrap gap-2">
          {onRefresh ? (
            <Button variant="outline" onClick={onRefresh} disabled={loading}>
              <RefreshCwIcon className="mr-2 size-4" />
              Refresh
            </Button>
          ) : null}
          {onExportFocus ? (
            <>
              <Button
                variant="outline"
                onClick={() => {
                  void onExportFocus("json");
                }}
                disabled={exporting !== null}
              >
                <FileJsonIcon className="mr-2 size-4" />
                {exporting === "json" ? "Exporting…" : "Export FOCUS 1.1 JSON"}
              </Button>
              <Button
                onClick={() => {
                  void onExportFocus("csv");
                }}
                disabled={exporting !== null}
              >
                <DownloadIcon className="mr-2 size-4" />
                {exporting === "csv" ? "Exporting…" : "Export FOCUS 1.1 CSV"}
              </Button>
            </>
          ) : null}
        </div>
      }
    >
      {exportError ? (
        <div
          role="alert"
          className="mb-4 flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-sm text-destructive"
        >
          <AlertTriangleIcon className="size-4 shrink-0" />
          <span>{exportError}</span>
        </div>
      ) : null}

      {error ? (
        <ErrorState
          title="Could not load FinOps insights"
          error={error}
          onRetry={onRefresh}
        />
      ) : loading || !insights || !forecast ? (
        <LoadingState
          label="Computing FinOps burn-rate forecast"
          variant="page"
        />
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <StatusBadge tone={statusTone(forecast.status)}>
                {statusLabel(forecast.status)}
              </StatusBadge>
              <span className="text-xs text-muted-foreground">
                {forecast.trend_pct >= 0 ? "+" : ""}
                {forecast.trend_pct.toFixed(1)}% half-window burn trend
              </span>
            </div>
            {forecast.monthly_budget_usd ? (
              <span className="font-mono text-xs text-muted-foreground">
                Monthly budget: {formatUsd(forecast.monthly_budget_usd)}
              </span>
            ) : null}
          </div>

          <StatGrid>
            <Stat
              label="Projected 30d burn"
              value={formatUsd(forecast.projected_30d_spend_usd)}
              hint={`${formatUsd(forecast.total_spend_usd)} spent in ${forecast.period_days}d`}
            />
            <Stat
              label="Budget runway"
              value={formatRunway(
                forecast.days_until_budget_exhausted,
                forecast.monthly_budget_usd,
              )}
              hint={
                forecast.monthly_budget_usd
                  ? `Against ${formatUsd(forecast.monthly_budget_usd)} cap`
                  : "Set a budget_limit policy to track runway"
              }
            />
            <Stat
              label="Average daily spend"
              value={formatUsd(forecast.avg_daily_spend_usd)}
              hint="Per day across window"
            />
            <Stat
              label="Estimated savings"
              value={formatUsd(insights.total_estimated_savings_usd)}
              hint={`${insights.optimization_insights.length} optimization actions`}
            />
          </StatGrid>

          <Section
            title="Optimization recommendations"
            description="Actionable model-downgrade, prompt-caching, and context-pruning opportunities ranked by estimated savings."
          >
            {insights.optimization_insights.length === 0 ? (
              <EmptyState
                icon={<SparklesIcon />}
                title="No optimization gaps detected"
                description="Current model routing, prompt caching ratios, and context window sizes are within target efficiency thresholds."
              />
            ) : (
              <div className="space-y-3">
                {insights.optimization_insights.map((item) => (
                  <InsightCard
                    key={`${item.type}-${item.provider}-${item.model}`}
                    insight={item}
                  />
                ))}
              </div>
            )}
          </Section>

          <Section
            title="Model cost & cache efficiency"
            description="Per-model token volume, prompt cache hit rate, and spend contributing to the FOCUS 1.1 export."
          >
            {insights.model_breakdown.length === 0 ? (
              <EmptyState
                icon={<TrendingUpIcon />}
                title="No model spend in this window"
                description="Model-level cost and prompt caching metrics will appear once AI requests are metered."
              />
            ) : (
              <Panel className="overflow-x-auto p-0">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-border text-xs font-medium text-muted-foreground">
                      <th className="px-4 py-3">Provider / Model</th>
                      <th className="px-4 py-3 text-right">Requests</th>
                      <th className="px-4 py-3 text-right">Total tokens</th>
                      <th className="px-4 py-3 text-right">Cache hit ratio</th>
                      <th className="px-4 py-3 text-right">Window cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {insights.model_breakdown.map((row) => {
                      const ratio =
                        row.tokens > 0
                          ? (row.cached_tokens / row.tokens) * 100
                          : 0;
                      return (
                        <tr
                          key={`${row.provider}:${row.model}`}
                          className="border-b border-border last:border-b-0"
                        >
                          <td className="px-4 py-3">
                            <div className="font-medium">{row.model}</div>
                            <div className="font-mono text-xs text-muted-foreground">
                              {row.provider}
                            </div>
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs">
                            {formatCompact(row.requests)}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs">
                            {formatCompact(row.tokens)}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs">
                            {ratio.toFixed(1)}%
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs font-medium">
                            {formatUsd(row.cost_usd)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </Panel>
            )}
          </Section>

          {metering ? (
            <Section
              title="Telemetry ingest metering"
              description="Commercial ingest volume across telemetry events and usage metrics."
            >
              <StatGrid>
                <Stat
                  label="Total data points"
                  value={formatCompact(metering.total_data_points)}
                  hint={`${formatCompact(metering.breakdown.events)} events · ${formatCompact(metering.breakdown.usage_metrics)} metrics`}
                />
                <Stat
                  label="Data points / day"
                  value={formatCompact(metering.data_points_per_day)}
                  hint={`Across ${metering.window_days}d window`}
                />
                <Stat
                  label="Ingest volume / day"
                  value={`${metering.gb_per_day.toFixed(4)} GB`}
                  hint={`Tier: ${metering.retention_tier}`}
                />
              </StatGrid>
            </Section>
          ) : null}
        </div>
      )}
    </PageFrame>
  );
}
