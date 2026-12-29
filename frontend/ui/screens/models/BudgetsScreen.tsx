"use client";

import {
  Button,
  DataTable,
  PageFrame,
  StatusBadge,
  useUI,
  type Column,
  type StatusTone,
  Stat,
} from "@calliopelabs/ui";
import { CoinsIcon, PlusIcon, RefreshCwIcon } from "lucide-react";
import { useTranslations } from "next-intl";

import { SelectField } from "../../shared/SelectField";
import { formatCount, formatUsd } from "../../shared/figures";
import { useListController } from "../../shared/list-controller";
import {
  BUDGET_POLICIES_HREF,
  NEW_BUDGET_POLICY_HREF,
  type ShowbackEntry,
  type ShowbackGroup,
  type ShowbackReport,
  type ShowbackStatus,
  useBudgetLabels,
} from "./budgets";
import { areaCrumbs, useModelsFrame } from "./frame";

export interface BudgetsScreenProps {
  capabilities: readonly string[];
  group: ShowbackGroup;
  onGroupChange: (group: ShowbackGroup) => void;
  /** `GET /budgets/showback?group_by=`; null before the first answer. */
  report: ShowbackReport | null;
  loading?: boolean;
  error?: { message: string } | null;
  onRetry?: () => void;
  onRefresh?: () => void;
  locale?: string;
}

const STATUS: Record<ShowbackStatus, { tone: StatusTone; label: string }> = {
  reconciled: { tone: "ok", label: "reconciled" },
  unreconciled: { tone: "warn", label: "pending" },
  anomaly: { tone: "error", label: "anomaly" },
};

/**
 * Usage > Budgets (`/usage/budgets`, formerly `/budgets/showback`): spend
 * admitted against budget policies, reconciled with what the providers
 * report. The budgets themselves are `budget_limit` policies, edited in
 * Policies, which the header links to.
 */
export function BudgetsScreen({
  capabilities,
  group,
  onGroupChange,
  report,
  loading,
  error,
  onRetry,
  onRefresh,
  locale = "en",
}: BudgetsScreenProps) {
  const { SHOWBACK_GROUPS } = useBudgetLabels();
  const t = useTranslations("models.budgetsScreen");
  const { usageTabs } = useModelsFrame();
  const { Link } = useUI();
  const canMutate = capabilities.includes("mutate");
  const entries = report?.entries ?? [];
  const totalRequests = entries.reduce((s, e) => s + e.requests, 0);
  const pending = entries.reduce((s, e) => s + e.unreconciled_requests, 0);
  const reconciledRequests = Math.max(0, totalRequests - pending);
  const reconciledPct =
    totalRequests > 0
      ? Math.round((reconciledRequests / totalRequests) * 100)
      : 100;
  const totalCommitted =
    report?.totals.committed_usd ??
    entries.reduce((s, e) => s + e.committed_usd, 0);
  const reportedRatioPct =
    report?.totals.actual_usd != null && totalCommitted > 0
      ? Math.round((report.totals.actual_usd / totalCommitted) * 100)
      : null;
  const anomalies = entries.filter((e) => e.anomaly).length;
  const groupLabel =
    SHOWBACK_GROUPS.find((g) => g.value === group)?.label ?? group;
  const waiting = loading && !report;

  const controller = useListController({
    rows: entries,
    loading,
    error,
    onRetry,
  });
  const columns: Column<ShowbackEntry>[] = [
    {
      id: "dimension",
      header: groupLabel,
      cell: (e) =>
        e.dimension_id ? (
          <span className="font-mono text-xs [overflow-wrap:anywhere]">
            {e.dimension_id}
          </span>
        ) : (
          <span className="text-muted-foreground">Unassigned</span>
        ),
    },
    {
      id: "requests",
      header: t("requests"),
      align: "right",
      width: "w-28",
      cell: (e) => (
        <span className="font-mono text-xs tabular-nums">
          {formatCount(e.requests, locale)}
        </span>
      ),
    },
    {
      id: "committed",
      header: t("committed"),
      align: "right",
      width: "w-32",
      cell: (e) => (
        <span className="font-mono text-xs tabular-nums">
          {formatUsd(e.committed_usd, locale)}
        </span>
      ),
    },
    {
      id: "actual",
      header: t("providerReported"),
      align: "right",
      width: "w-36",
      cell: (e) =>
        e.actual_usd == null ? (
          <span className="text-xs text-muted-foreground">Not yet</span>
        ) : (
          <span className="font-mono text-xs tabular-nums">
            {formatUsd(e.actual_usd, locale)}
          </span>
        ),
    },
    {
      id: "share",
      header: t("spendShare"),
      width: "w-36",
      cell: (e) => {
        const pct =
          totalCommitted > 0
            ? Math.min(
                100,
                Math.round((e.committed_usd / totalCommitted) * 100),
              )
            : 0;
        const barColor =
          e.status === "anomaly"
            ? "bg-danger-fg"
            : e.status === "unreconciled"
              ? "bg-warning-fg"
              : "bg-primary";
        return (
          <div className="flex items-center gap-2">
            <div
              role="progressbar"
              aria-label={t("spendShare")}
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted"
            >
              <div
                className={`h-full rounded-full ${barColor}`}
                style={{ width: `${pct}%` }}
              />
            </div>
            <span className="w-9 text-right font-mono text-xs tabular-nums text-muted-foreground">
              {pct}%
            </span>
          </div>
        );
      },
    },
    {
      id: "status",
      header: t("status"),
      width: "w-32",
      cell: (e) => (
        <StatusBadge tone={STATUS[e.status]?.tone ?? "muted"}>
          {STATUS[e.status]?.label ?? e.status}
        </StatusBadge>
      ),
    },
  ];

  return (
    <PageFrame
      crumbs={areaCrumbs(capabilities, "usage")}
      title={t("usage")}
      description={t("spendAdmittedAgainstBudgetPolicies")}
      tabs={usageTabs("budgets")}
      tabsLabel={t("usageTabs")}
      primaryAction={
        <div className="flex flex-wrap items-center gap-2">
          <Button asChild size="sm" variant="outline">
            <Link href={BUDGET_POLICIES_HREF}>{t("budgetPolicies")}</Link>
          </Button>
          {canMutate && (
            <Button asChild size="sm">
              <Link href={NEW_BUDGET_POLICY_HREF}>
                <PlusIcon aria-hidden />
                {t("newBudgetPolicy")}
              </Link>
            </Button>
          )}
        </div>
      }
      filters={
        <div className="flex flex-wrap items-center gap-3">
          <SelectField
            label={t("groupBy")}
            value={group}
            options={SHOWBACK_GROUPS}
            onChange={(v) => onGroupChange(v as ShowbackGroup)}
          />
          {onRefresh && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onRefresh}
              disabled={loading}
            >
              <RefreshCwIcon aria-hidden />
              {t("refresh")}
            </Button>
          )}
        </div>
      }
    >
      {!error && (
        <div
          role="group"
          aria-label={t("budgetTotals")}
          className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
        >
          <Stat
            label={t("committed")}
            value={formatUsd(report?.totals.committed_usd, locale)}
            hint={t("admittedByBudgetPolicies")}
            loading={waiting}
          />
          <Stat
            label={t("providerReported")}
            value={
              report?.totals.actual_usd == null
                ? t("notYet")
                : formatUsd(report.totals.actual_usd, locale)
            }
            hint={t("fromTheProvidersUsageApis")}
            loading={waiting}
          />
          <Stat
            label={t("pendingReconciliation")}
            value={formatCount(pending, locale)}
            hint={pending ? t("requestsTheProviderHasNot") : t("allCurrent")}
            loading={waiting}
          />
          <Stat
            label={t("anomalies")}
            value={formatCount(anomalies, locale)}
            hint={t("reportedSpendDiffersFromCommitted")}
            loading={waiting}
          />
        </div>
      )}
      {!error && report && entries.length > 0 && (
        <div className="rounded-lg border border-border bg-card p-3">
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-medium text-foreground">
              {t("reconciliationHealth")}
            </span>
            <span className="text-muted-foreground tabular-nums">
              {t("reconciledSummary", {
                percent: reconciledPct,
                reconciled: formatCount(reconciledRequests, locale),
                total: formatCount(totalRequests, locale),
              })}
              {reportedRatioPct !== null && (
                <>
                  {" · "}
                  {t("providerVariance", { percent: reportedRatioPct })}
                </>
              )}
            </span>
          </div>
          <div
            role="progressbar"
            aria-label={t("reconciliationHealth")}
            aria-valuenow={reconciledPct}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-2 w-full overflow-hidden rounded-full bg-muted"
          >
            <div
              className={`h-full rounded-full ${
                anomalies > 0
                  ? "bg-danger-fg"
                  : reconciledPct < 95
                    ? "bg-warning-fg"
                    : "bg-primary"
              }`}
              style={{ width: `${reconciledPct}%` }}
            />
          </div>
        </div>
      )}
      <DataTable
        label={t("spendBy", { group: groupLabel.toLowerCase() })}
        controller={controller}
        columns={columns}
        getRowId={(e) => `${e.dimension_id}:${e.status}`}
        empty={{
          icon: <CoinsIcon />,
          title: t("noBudgetChargesYet"),
          description: t("chargesAppearOnceAnAgent"),
          actionHref: BUDGET_POLICIES_HREF,
          actionLabel: t("openBudgetPolicies"),
        }}
      />
      {report && (
        <p className="text-xs text-muted-foreground">
          Source: <span className="font-mono">{report.source}</span>
        </p>
      )}
    </PageFrame>
  );
}
