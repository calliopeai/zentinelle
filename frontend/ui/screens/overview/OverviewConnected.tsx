"use client";

import * as React from "react";

import { useComplianceAlerts } from "@/graphql/alerts/hooks";
import { useDashboardStats } from "@/graphql/dashboard/hooks";
import { useRiskStats } from "@/graphql/risks/hooks";
import { authenticatedFetch } from "@/lib/auth/fetch";

import { OverviewScreen } from "./OverviewScreen";
import { toOverview, type FleetEffectivenessSummary } from "./overview-model";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

/** Secondary REST signals for Overview; failures resolve to null so Overview never breaks. */
export interface OverviewRestClient {
  effectiveness: () => Promise<FleetEffectivenessSummary | null>;
  pendingApprovals: () => Promise<number | null>;
}

async function safeJson<T>(url: string): Promise<T | null> {
  try {
    const response = await authenticatedFetch(url, {
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}

export const overviewRest: OverviewRestClient = {
  effectiveness: async () => {
    const body = await safeJson<Partial<FleetEffectivenessSummary>>(
      `${API_URL}/effectiveness?window_hours=24`,
    );
    if (
      !body ||
      typeof body.status !== "string" ||
      !body.tasks ||
      !body.tools
    ) {
      return null;
    }
    return body as FleetEffectivenessSummary;
  },
  pendingApprovals: async () => {
    const body = await safeJson<{ requests?: unknown[]; count?: number }>(
      `${API_URL}/approvals/requests?status=pending`,
    );
    if (!body) return null;
    if (Array.isArray(body.requests)) return body.requests.length;
    if (typeof body.count === "number") return body.count;
    return null;
  },
};

export interface OverviewConnectedProps {
  canMutate: boolean;
  /** Override for pending approvals count; when omitted, fetched from REST. */
  pendingApprovals?: number | null;
  stagedChanges?: number | null;
  /** Injectable REST client for tests and stories. */
  client?: OverviewRestClient;
  now?: Date;
}

/**
 * The Overview on the app's own hooks: what `app/(app)/dashboard/page.tsx`
 * renders. Three GraphQL queries plus two best-effort REST reads
 * (fleet effectiveness and pending approvals) that degrade silently on error.
 */
export function OverviewConnected({
  canMutate,
  pendingApprovals,
  stagedChanges,
  client = overviewRest,
  now,
}: OverviewConnectedProps) {
  const dashboard = useDashboardStats();
  const risk = useRiskStats();
  const alerts = useComplianceAlerts({ status: "open" });

  const [restAttempt, setRestAttempt] = React.useState(0);
  const [effectiveness, setEffectiveness] =
    React.useState<FleetEffectivenessSummary | null>(null);
  const [restApprovals, setRestApprovals] = React.useState<number | null>(null);

  React.useEffect(() => {
    let live = true;
    void client
      .effectiveness()
      .then((value) => {
        if (live) setEffectiveness(value);
      })
      .catch(() => {
        if (live) setEffectiveness(null);
      });
    if (pendingApprovals === undefined) {
      void client
        .pendingApprovals()
        .then((value) => {
          if (live) setRestApprovals(value);
        })
        .catch(() => {
          if (live) setRestApprovals(null);
        });
    }
    return () => {
      live = false;
    };
  }, [client, pendingApprovals, restAttempt]);

  const resolvedApprovals =
    pendingApprovals !== undefined ? pendingApprovals : restApprovals;

  // Wait for the three GraphQL queries, so a tile never reads "not available"
  // while its query is merely slower than the headline.
  const settled = !dashboard.loading && !risk.loading && !alerts.loading;
  const data =
    settled && dashboard.data !== undefined
      ? toOverview({
          stats: dashboard.stats,
          riskStats: risk.stats,
          openAlerts: alerts.alerts,
          pendingApprovals: resolvedApprovals,
          stagedChanges,
          effectiveness,
        })
      : null;

  return (
    <OverviewScreen
      data={data}
      loading={!settled}
      error={dashboard.error ?? null}
      attentionError={risk.error ?? alerts.error ?? null}
      canMutate={canMutate}
      onRetry={() => {
        void dashboard.refetch();
        void risk.refetch();
        void alerts.refetch();
        setRestAttempt((n) => n + 1);
      }}
      now={now}
    />
  );
}
