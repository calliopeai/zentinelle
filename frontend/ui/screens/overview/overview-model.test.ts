import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import en from "@/messages/en.json";

import {
  dashboardStats,
  emptyDashboardStats,
} from "../../storybook/fixtures/dashboard";
import {
  degradedFleetEffectiveness,
  fleetEffectiveness,
  openAlerts,
  quietRiskStats,
  riskStats,
} from "../../storybook/fixtures/overview";
import { timeAgo, toOverview, type Copy } from "./overview-model";

// Untyped, as the components' translators are: keys come from the model.
const translator = (namespace: string) => {
  const t = createTranslator({ locale: "en", messages: en }) as (
    key: string,
    values?: Copy["values"],
  ) => string;
  return (copy: Copy) => t(`${namespace}.${copy.key}`, copy.values);
};

describe("toOverview", () => {
  it("orders what needs attention, most urgent first, and leaves zeros out", () => {
    const { attention } = toOverview({
      stats: dashboardStats.dashboardStats,
      riskStats: riskStats.riskStats,
      openAlerts: openAlerts.complianceAlerts,
      pendingApprovals: 4,
      stagedChanges: 0,
    });
    expect(attention.map((a) => a.kind)).toEqual([
      "alerts",
      "incidents",
      "approvals",
      "agents",
      "risks",
    ]);
    // The low alert is not counted.
    expect(attention[0].count).toBe(3);
    expect(translator("overview.attention")(attention[0].description)).toBe(
      "1 critical, 2 high",
    );
  });

  it("names only messages that overview has in en", () => {
    const overview = toOverview({
      stats: dashboardStats.dashboardStats,
      riskStats: riskStats.riskStats,
      openAlerts: openAlerts.complianceAlerts,
      pendingApprovals: 1,
      stagedChanges: 2,
    });
    const kpi = translator("overview.kpis");
    expect(overview.kpis.map((k) => k.detail && kpi(k.detail))).toEqual([
      expect.stringMatching(/active/),
      expect.stringMatching(/enabled/),
      expect.stringMatching(/SLA/),
      expect.stringMatching(/week/),
    ]);
    const attention = translator("overview.attention");
    for (const item of overview.attention) {
      expect(
        attention({ key: `${item.kind}.title`, values: { count: item.count } }),
      ).not.toBe(`overview.attention.${item.kind}.title`);
      expect(attention(item.description)).not.toMatch(/^overview\./);
    }
    expect(attention({ key: "approvals.title", values: { count: 1 } })).toBe(
      "1 action waiting for approval",
    );
    const steps = translator("overview.onboarding");
    for (const step of overview.onboarding ?? []) {
      if (step.known) expect(steps({ key: `steps.${step.key}` })).toBeTruthy();
    }
  });

  it("leaves a REST count out when it is absent", () => {
    const { attention } = toOverview({
      stats: emptyDashboardStats.dashboardStats,
      riskStats: quietRiskStats.riskStats,
      openAlerts: [],
    });
    expect(attention).toEqual([]);
  });

  it("marks incidents unavailable when GetRiskStats failed", () => {
    const { kpis } = toOverview({
      stats: dashboardStats.dashboardStats,
      riskStats: null,
      openAlerts: [],
    });
    expect(kpis.find((k) => k.key === "incidents")?.value).toBeNull();
  });

  it("derives setup steps from the counts when there is no checklist", () => {
    const empty = toOverview({
      stats: emptyDashboardStats.dashboardStats,
      riskStats: null,
      openAlerts: [],
    });
    expect(empty.onboarding?.map((s) => [s.key, s.done])).toEqual([
      ["register_agent", false],
      ["create_policy", false],
    ]);
    const setUp = toOverview({
      stats: { ...dashboardStats.dashboardStats!, checklist: null },
      riskStats: null,
      openAlerts: [],
    });
    expect(setUp.onboarding).toBeNull();
  });

  it("hides a dismissed checklist", () => {
    const stats = dashboardStats.dashboardStats!;
    const { onboarding } = toOverview({
      stats: { ...stats, checklist: { ...stats.checklist!, dismissed: true } },
      riskStats: null,
      openAlerts: [],
    });
    expect(onboarding).toBeNull();
  });

  it("treats a null dashboard (signed out) as empty", () => {
    const overview = toOverview({
      stats: null,
      riskStats: null,
      openAlerts: [],
    });
    expect(overview.kpis[0].value).toBe(0);
    expect(overview.activity).toEqual([]);
    expect(overview.effectiveness).toBeNull();
    expect(overview.pendingApprovals).toBeNull();
  });

  it("maps fleet effectiveness and surfaces thrashing sessions in attention", () => {
    const healthy = toOverview({
      stats: dashboardStats.dashboardStats,
      riskStats: quietRiskStats.riskStats,
      openAlerts: [],
      pendingApprovals: 3,
      effectiveness: fleetEffectiveness,
    });
    expect(healthy.effectiveness).toMatchObject({
      score: 91.4,
      status: "effective",
      completionRatePct: 93,
      thrashingSessions: 0,
      tone: "ok",
    });
    expect(healthy.pendingApprovals).toBe(3);
    expect(healthy.attention.map((a) => a.kind)).toEqual([
      "approvals",
      "agents",
    ]);

    const degraded = toOverview({
      stats: dashboardStats.dashboardStats,
      riskStats: quietRiskStats.riskStats,
      openAlerts: [],
      effectiveness: degradedFleetEffectiveness,
    });
    expect(degraded.effectiveness?.tone).toBe("warn");
    expect(degraded.attention.map((a) => a.kind)).toEqual([
      "agents",
      "thrashing",
    ]);
    const thrashing = degraded.attention.find((a) => a.kind === "thrashing")!;
    expect(
      translator("overview.attention")({
        key: "thrashing.title",
        values: { count: thrashing.count },
      }),
    ).toBe("2 thrashing sessions detected");
  });
});

describe("timeAgo", () => {
  const now = new Date("2026-10-16T15:00:00Z");
  it.each([
    ["2026-10-16T14:59:40Z", "Just now"],
    ["2026-10-16T14:02:00Z", "58 min ago"],
    ["2026-10-16T12:00:00Z", "3 h ago"],
    ["2026-10-14T12:00:00Z", "2 d ago"],
    [null, "Unknown time"],
  ])("%s is %s", (iso, words) => {
    expect(translator("overview.recentActivity.time")(timeAgo(iso, now))).toBe(
      words,
    );
  });
});
