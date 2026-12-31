import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import type {
  FinOpsInsightsPayload,
  IngestMeteringPayload,
} from "@/lib/finops";
import en from "@/messages/en.json";
import { ROLE_CAPABILITIES } from "@/ui/product";

import {
  FinOpsInsightsScreen,
  type FinOpsInsightsScreenProps,
} from "./FinOpsInsightsScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

const INSIGHTS: FinOpsInsightsPayload = {
  tenant_id: "acme-prod",
  window_days: 30,
  burn_rate_forecast: {
    period_days: 30,
    monthly_budget_usd: 5000,
    total_spend_usd: 3600,
    avg_daily_spend_usd: 120,
    projected_30d_spend_usd: 4250,
    trend_pct: 18.4,
    days_until_budget_exhausted: 11.7,
    status: "warning",
  },
  optimization_insights: [
    {
      type: "model_downgrade_candidate",
      severity: "high",
      provider: "anthropic",
      model: "claude-opus-4-1",
      title: "Route routine traffic off flagship model claude-opus-4-1",
      recommendation: "Configure soft-budget downgrade routing.",
      current_cost_usd: 2100,
      estimated_savings_usd: 1260,
      metrics: { tokens: 45_000_000, requests: 12_400 },
    },
    {
      type: "prompt_cache_opportunity",
      severity: "medium",
      provider: "openai",
      model: "gpt-5",
      title: "Enable prompt caching for gpt-5",
      recommendation: "Enable provider prompt caching.",
      current_cost_usd: 950,
      estimated_savings_usd: 332.5,
      metrics: { tokens: 32_000_000, cached_tokens: 1_344_000 },
    },
  ],
  total_estimated_savings_usd: 1592.5,
  daily_costs: [{ date: "2026-12-30", cost_usd: 120 }],
  model_breakdown: [
    {
      provider: "anthropic",
      model: "claude-opus-4-1",
      tokens: 45_000_000,
      cached_tokens: 9_000_000,
      cost_usd: 2100,
      requests: 12_400,
    },
  ],
};

const METERING: IngestMeteringPayload = {
  tenant_id: "acme-prod",
  window_days: 30,
  retention_tier: "compliance_365d",
  total_data_points: 482_000,
  data_points_per_day: 16_066.67,
  estimated_bytes: 214_748_364,
  gb_per_day: 0.0067,
  breakdown: { events: 310_000, usage_metrics: 172_000 },
};

function renderScreen(overrides: Partial<FinOpsInsightsScreenProps> = {}) {
  const props: FinOpsInsightsScreenProps = {
    capabilities: ROLE_CAPABILITIES.finops_analyst,
    windowDays: 30,
    onWindowDaysChange: vi.fn(),
    insights: INSIGHTS,
    metering: METERING,
    onRefresh: vi.fn(),
    onExportFocus: vi.fn(async () => undefined),
    ...overrides,
  };
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <FinOpsInsightsScreen {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
  return props;
}

describe("FinOpsInsightsScreen", () => {
  it("renders burn-rate forecast, budget runway, optimization insights, and FOCUS 1.1 exports", async () => {
    const user = userEvent.setup();
    const props = renderScreen();

    expect(
      screen.getByRole("heading", { name: "FinOps Insights & FOCUS 1.1" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Elevated burn")).toBeInTheDocument();
    expect(screen.getByText("11.7 days")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Route routine traffic off flagship model claude-opus-4-1",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Enable prompt caching for gpt-5"),
    ).toBeInTheDocument();
    expect(screen.getByText("20.0%")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Export FOCUS 1.1 CSV" }),
    );
    expect(props.onExportFocus).toHaveBeenCalledWith("csv");

    await user.click(
      screen.getByRole("button", { name: "Export FOCUS 1.1 JSON" }),
    );
    expect(props.onExportFocus).toHaveBeenCalledWith("json");
  });

  it("blocks access when user lacks canViewFinOps capability", () => {
    renderScreen({ capabilities: ROLE_CAPABILITIES.viewer });

    expect(screen.getByText("FinOps access required")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export FOCUS 1.1 CSV" }),
    ).not.toBeInTheDocument();
  });
});
