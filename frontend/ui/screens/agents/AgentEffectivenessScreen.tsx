"use client";

import {
  DefinitionList,
  ErrorState,
  LoadingState,
  Panel,
  Section,
  Segmented,
  Stat,
  StatusBadge,
} from "@calliopelabs/ui";
import { AlertTriangleIcon, InfoIcon } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  EFFECTIVENESS_STATUS_TONE,
  formatNumber,
  formatPercent,
  formatTaskCost,
  formatTime,
  formatUsd,
  toneOf,
  words,
} from "./format";

export type EffectivenessWindowHours = 24 | 168 | 720;

export const EFFECTIVENESS_PERIODS = [
  { value: "24", label: "24h" },
  { value: "168", label: "7d" },
  { value: "720", label: "30d" },
] as const;

export type EffectivenessPeriod =
  (typeof EFFECTIVENESS_PERIODS)[number]["value"];

export type EffectivenessStatus =
  "effective" | "degraded" | "ineffective" | "insufficient_data";

/** GET /agent/{agent_id}/effectiveness (backend/zentinelle/services/effectiveness.py). */
export interface AgentEffectivenessData {
  tenant_id: string;
  agent_id: string | null;
  window_hours: number;
  since: string;
  as_of: string;
  effectiveness_score: number | null;
  status: EffectivenessStatus;
  tasks: {
    total: number;
    completed: number;
    failed: number;
    abandoned: number;
    blocked_by_policy: number;
    escalated: number;
    completion_rate: number | null;
    avg_turns: number | null;
  };
  tools: {
    total: number;
    succeeded: number;
    failed: number;
    success_rate: number | null;
    thrashing_sessions: number;
  };
  assertions: {
    evaluated: number;
    passed: number;
    failed: number;
    pass_rate: number | null;
    failed_by_type: Record<string, number>;
  };
  efficiency: {
    total_tokens: number;
    cache_read_tokens: number;
    cache_hit_ratio: number;
    total_cost_usd: number;
    cost_per_completed_task_usd: number | null;
  };
  policy_friction: {
    actions_evaluated: number;
    blocks: number;
    approvals_held: number;
    friction_rate: number;
  };
  findings: string[];
}

export interface AgentEffectivenessScreenProps {
  /** Selected lookback window in hours: "24" (24h), "168" (7d), or "720" (30d). */
  period: EffectivenessPeriod;
  onPeriodChange: (period: EffectivenessPeriod) => void;
  /** Scorecard from GET /agent/{agent_id}/effectiveness; null while loading or on error. */
  data: AgentEffectivenessData | null;
  loading: boolean;
  error?: { message: string } | null;
  onRetry?: () => void;
}

/**
 * Agent effectiveness scorecard: composite score (0-100), four core
 * deterministic metrics, functional contract assertions breakdown, and
 * actionable findings.
 */
export function AgentEffectivenessScreen({
  period,
  onPeriodChange,
  data,
  loading,
  error,
  onRetry,
}: AgentEffectivenessScreenProps) {
  const t = useTranslations("agents.effectiveness");

  const statusLabel = (status: EffectivenessStatus) =>
    t.has(`statuses.${status}`) ? t(`statuses.${status}`) : words(status);

  const failedByType = data
    ? Object.entries(data.assertions.failed_by_type).sort(
        ([, a], [, b]) => b - a,
      )
    : [];

  return (
    <>
      <Section
        title={t("title")}
        description={t("description")}
        action={
          <Segmented
            label={t("period")}
            value={period}
            options={EFFECTIVENESS_PERIODS}
            onValueChange={onPeriodChange}
          />
        }
      >
        {error ? (
          <ErrorState title={t("error")} error={error} onRetry={onRetry} />
        ) : loading || !data ? (
          <LoadingState label={t("loading")} variant="page" />
        ) : (
          <div className="flex flex-col gap-4">
            <Panel>
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-col gap-1">
                  <span className="text-muted-foreground text-xs font-medium">
                    {t("scoreLabel")}
                  </span>
                  <div className="flex items-baseline gap-2">
                    <span className="font-mono text-3xl font-semibold tabular-nums">
                      {data.effectiveness_score != null
                        ? data.effectiveness_score.toFixed(1)
                        : t("noScore")}
                    </span>
                    {data.effectiveness_score != null && (
                      <span className="text-muted-foreground font-mono text-sm">
                        {t("scoreOutOf")}
                      </span>
                    )}
                    <StatusBadge
                      tone={toneOf(EFFECTIVENESS_STATUS_TONE, data.status)}
                    >
                      {statusLabel(data.status)}
                    </StatusBadge>
                  </div>
                </div>
                <div className="text-muted-foreground flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
                  {data.tasks.avg_turns != null && (
                    <span className="font-mono tabular-nums">
                      {t("avgTurns", {
                        turns: data.tasks.avg_turns.toFixed(1),
                      })}
                    </span>
                  )}
                  {data.as_of && (
                    <span className="font-mono">
                      {t("asOf", { time: formatTime(data.as_of) })}
                    </span>
                  )}
                </div>
              </div>
            </Panel>

            <div
              role="group"
              aria-label={t("metricsLabel")}
              className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
            >
              <Stat
                label={t("stats.completionRate")}
                value={formatPercent(data.tasks.completion_rate)}
                hint={
                  data.tasks.total > 0
                    ? t("stats.completionHint", {
                        completed: formatNumber(data.tasks.completed),
                        total: formatNumber(data.tasks.total),
                      })
                    : t("stats.completionEmpty")
                }
              />
              <Stat
                label={
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    <span>{t("stats.toolSuccessRate")}</span>
                    {data.tools.thrashing_sessions > 0 && (
                      <StatusBadge tone="warn">
                        {t("stats.thrashingTag", {
                          count: data.tools.thrashing_sessions,
                        })}
                      </StatusBadge>
                    )}
                  </span>
                }
                value={formatPercent(data.tools.success_rate)}
                hint={
                  data.tools.total > 0
                    ? t("stats.toolHint", {
                        succeeded: formatNumber(data.tools.succeeded),
                        total: formatNumber(data.tools.total),
                      })
                    : t("stats.toolEmpty")
                }
              />
              <Stat
                label={t("stats.costPerTask")}
                value={formatTaskCost(
                  data.efficiency.cost_per_completed_task_usd,
                )}
                hint={t("stats.costHint", {
                  cacheHit: formatPercent(data.efficiency.cache_hit_ratio),
                  totalCost: formatUsd(data.efficiency.total_cost_usd),
                })}
              />
              <Stat
                label={t("stats.policyFriction")}
                value={formatPercent(data.policy_friction.friction_rate)}
                hint={
                  data.policy_friction.actions_evaluated > 0
                    ? t("stats.frictionHint", {
                        blocks: formatNumber(data.policy_friction.blocks),
                        held: formatNumber(data.policy_friction.approvals_held),
                        evaluated: formatNumber(
                          data.policy_friction.actions_evaluated,
                        ),
                      })
                    : t("stats.frictionEmpty")
                }
              />
            </div>
          </div>
        )}
      </Section>

      {!error && !loading && data && (
        <>
          <Section
            title={t("assertions.title")}
            description={t("assertions.description")}
          >
            {data.assertions.evaluated === 0 ? (
              <p className="text-muted-foreground text-sm">
                {t("assertions.empty")}
              </p>
            ) : (
              <div className="flex flex-col gap-4">
                <Panel>
                  <DefinitionList
                    columns={2}
                    items={[
                      {
                        term: t("assertions.evaluated"),
                        description: (
                          <span className="font-mono tabular-nums">
                            {formatNumber(data.assertions.evaluated)}
                          </span>
                        ),
                      },
                      {
                        term: t("assertions.passed"),
                        description: (
                          <span className="font-mono tabular-nums">
                            {formatNumber(data.assertions.passed)}
                          </span>
                        ),
                      },
                      {
                        term: t("assertions.failed"),
                        description: (
                          <span className="font-mono tabular-nums">
                            {formatNumber(data.assertions.failed)}
                          </span>
                        ),
                      },
                      {
                        term: t("assertions.passRate"),
                        description: (
                          <span className="font-mono tabular-nums">
                            {formatPercent(data.assertions.pass_rate)}
                          </span>
                        ),
                      },
                    ]}
                  />
                </Panel>
                {failedByType.length > 0 && (
                  <Panel title={t("assertions.failedByType")}>
                    <ul className="divide-y">
                      {failedByType.map(([type, count]) => (
                        <li
                          key={type}
                          className="flex items-center justify-between gap-3 py-2 first:pt-0 last:pb-0"
                        >
                          <span className="font-mono text-xs [overflow-wrap:anywhere]">
                            {type}
                          </span>
                          <StatusBadge tone="error">
                            {t("assertions.failedCount", { count })}
                          </StatusBadge>
                        </li>
                      ))}
                    </ul>
                  </Panel>
                )}
              </div>
            )}
          </Section>

          <Section
            title={t("findings.title")}
            description={t("findings.description")}
          >
            {data.findings.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                {t("findings.empty")}
              </p>
            ) : (
              <ul className="divide-y rounded-lg border">
                {data.findings.map((finding, index) => (
                  <li
                    key={`${index}-${finding}`}
                    className="flex items-start gap-2.5 px-3 py-2.5 text-sm"
                  >
                    {data.status === "insufficient_data" ? (
                      <InfoIcon
                        aria-hidden="true"
                        className="text-muted-foreground mt-0.5 size-4 shrink-0"
                      />
                    ) : (
                      <AlertTriangleIcon
                        aria-hidden="true"
                        className="text-muted-foreground mt-0.5 size-4 shrink-0"
                      />
                    )}
                    <span className="min-w-0 [overflow-wrap:anywhere]">
                      {finding}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Section>
        </>
      )}
    </>
  );
}
