import {
  Button,
  ErrorState,
  PageFrame,
  Section,
  Stat,
  StatGrid,
  useUI,
} from "@calliopelabs/ui";
import { SparklesIcon } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { formatCount } from "../../shared/figures";
import { NeedsAttention } from "./NeedsAttention";
import { OnboardingCard } from "./OnboardingCard";
import { OverviewKpis } from "./OverviewKpis";
import type { Kpi, OverviewData } from "./overview-model";
import { RecentActivity } from "./RecentActivity";

export interface OverviewScreenProps {
  /** `null` while the first answer is on its way. */
  data: OverviewData | null;
  loading?: boolean;
  /** DashboardStats failed: there is no overview to show. */
  error?: { message: string } | null;
  /** A secondary signal (risk statistics, alerts) failed; the rest shows. */
  attentionError?: { message: string } | null;
  canMutate: boolean;
  onRetry?: () => void;
  now?: Date;
}

const PLACEHOLDER_KPIS: Kpi[] = (
  ["agents", "policies", "incidents", "events"] as const
).map((key) => ({ key, value: null, detail: null, href: "/dashboard" }));

/**
 * Overview (`/dashboard`; `/governance` and `/demo` redirect here): headline
 * numbers that link into their areas, what needs attention, the setup steps
 * while any are left, and the latest activity. One screen, no charts,
 * nothing that needs a whole list. The assistant is one link away.
 */
export function OverviewScreen({
  data,
  loading = false,
  error,
  attentionError,
  canMutate,
  onRetry,
  now,
}: OverviewScreenProps) {
  const { Link } = useUI();
  const t = useTranslations("overview.screen");
  const locale = useLocale();
  const assistant = (
    <Button asChild variant="outline" size="sm">
      <Link href="/assistant">
        <SparklesIcon aria-hidden />
        {t("openAssistant")}
      </Link>
    </Button>
  );
  if (error) {
    return (
      <PageFrame title={t("title")} primaryAction={assistant}>
        <ErrorState title={t("error")} error={error} onRetry={onRetry} />
      </PageFrame>
    );
  }
  const pending = loading || !data;
  return (
    <PageFrame
      title={t("title")}
      description={t("description")}
      primaryAction={assistant}
    >
      <div className="space-y-8">
        <Section title={t("atAGlance")}>
          <OverviewKpis
            kpis={data?.kpis ?? PLACEHOLDER_KPIS}
            loading={pending}
          />
        </Section>
        {!pending && data.effectiveness && (
          <Section
            title={t("fleetEffectiveness")}
            action={
              <Link
                href="/agents"
                className="text-muted-foreground hover:text-foreground text-sm underline-offset-2 hover:underline"
              >
                {t("viewAgents")}
              </Link>
            }
          >
            <StatGrid>
              <Stat
                label={t("effectiveness.scoreLabel")}
                value={
                  data.effectiveness.score !== null
                    ? t("effectiveness.scoreOutOf", {
                        score: data.effectiveness.score.toFixed(1),
                      })
                    : t("effectiveness.scoreUnavailable")
                }
                hint={t(`effectiveness.statuses.${data.effectiveness.status}`)}
                href="/agents"
                tone={data.effectiveness.tone}
              />
              <Stat
                label={t("effectiveness.completionLabel")}
                value={
                  data.effectiveness.completionRatePct !== null
                    ? `${data.effectiveness.completionRatePct}%`
                    : null
                }
                hint={
                  data.effectiveness.tasksTotal > 0
                    ? t("effectiveness.completionDetail", {
                        completed: data.effectiveness.tasksCompleted,
                        total: data.effectiveness.tasksTotal,
                      })
                    : t("effectiveness.noTasks")
                }
                href="/agents"
                tone={
                  data.effectiveness.completionRatePct === null
                    ? undefined
                    : data.effectiveness.completionRatePct >= 80
                      ? "ok"
                      : "warn"
                }
              />
              <Stat
                label={t("effectiveness.thrashingLabel")}
                value={formatCount(
                  data.effectiveness.thrashingSessions,
                  locale,
                )}
                hint={
                  data.effectiveness.thrashingSessions > 0
                    ? t("effectiveness.thrashingWarning", {
                        count: data.effectiveness.thrashingSessions,
                      })
                    : t("effectiveness.thrashingClear")
                }
                href="/agents"
                tone={data.effectiveness.thrashingSessions > 0 ? "warn" : "ok"}
              />
              <Stat
                label={t("effectiveness.approvalsLabel")}
                value={
                  data.pendingApprovals === null
                    ? null
                    : formatCount(data.pendingApprovals, locale)
                }
                hint={
                  data.pendingApprovals && data.pendingApprovals > 0
                    ? t("effectiveness.approvalsWaiting", {
                        count: data.pendingApprovals,
                      })
                    : t("effectiveness.approvalsClear")
                }
                href="/agents/approvals"
                tone={
                  data.pendingApprovals && data.pendingApprovals > 0
                    ? "warn"
                    : "ok"
                }
              />
            </StatGrid>
          </Section>
        )}
        <div className="grid gap-8 lg:grid-cols-2">
          <Section title={t("needsAttention")}>
            <NeedsAttention
              items={data?.attention ?? []}
              loading={pending}
              error={pending ? null : attentionError}
              onRetry={onRetry}
            />
          </Section>
          {data?.onboarding && (
            <Section title={t("getStarted")}>
              <OnboardingCard steps={data.onboarding} canMutate={canMutate} />
            </Section>
          )}
          <Section
            title={t("recentActivity")}
            action={
              <Link
                href="/audit-logs"
                className="text-muted-foreground hover:text-foreground text-sm underline-offset-2 hover:underline"
              >
                {t("auditLog")}
              </Link>
            }
            className={data?.onboarding ? "lg:col-span-2" : undefined}
          >
            <RecentActivity
              entries={data?.activity ?? []}
              loading={pending}
              now={now}
            />
          </Section>
        </div>
      </div>
    </PageFrame>
  );
}
