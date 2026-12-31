import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import type {
  FinOpsInsightsPayload,
  IngestMeteringPayload,
} from "@/lib/finops";
import { ROLE_CAPABILITIES } from "@/ui/product";
import { ShellStory } from "../../storybook/ShellStory";
import { FinOpsInsightsScreen } from "./FinOpsInsightsScreen";

const SAMPLE_INSIGHTS: FinOpsInsightsPayload = {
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
      recommendation:
        "Spend on flagship model claude-opus-4-1 ($2,100.00) exceeds the $50.00 threshold. Configure soft-budget downgrade routing to a mid-tier model for routine prompts for an estimated ~60% savings.",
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
      recommendation:
        "Cache hit ratio is 4.2% across 32,000,000 tokens. Enable provider prompt caching on repeated system prompts and tool schemas for an estimated ~35% input cost reduction.",
      current_cost_usd: 950,
      estimated_savings_usd: 332.5,
      metrics: {
        tokens: 32_000_000,
        cached_tokens: 1_344_000,
        cache_hit_ratio: 0.042,
        requests: 9_200,
      },
    },
  ],
  total_estimated_savings_usd: 1592.5,
  daily_costs: [
    { date: "2026-12-28", cost_usd: 110 },
    { date: "2026-12-29", cost_usd: 125 },
    { date: "2026-12-30", cost_usd: 132 },
  ],
  model_breakdown: [
    {
      provider: "anthropic",
      model: "claude-opus-4-1",
      tokens: 45_000_000,
      cached_tokens: 9_000_000,
      cost_usd: 2100,
      requests: 12_400,
    },
    {
      provider: "openai",
      model: "gpt-5",
      tokens: 32_000_000,
      cached_tokens: 1_344_000,
      cost_usd: 950,
      requests: 9_200,
    },
  ],
};

const SAMPLE_METERING: IngestMeteringPayload = {
  tenant_id: "acme-prod",
  window_days: 30,
  retention_tier: "compliance_365d",
  total_data_points: 482_000,
  data_points_per_day: 16_066.67,
  estimated_bytes: 214_748_364,
  gb_per_day: 0.0067,
  breakdown: {
    events: 310_000,
    usage_metrics: 172_000,
  },
};

const meta = {
  title: "Models & usage/Screens/FinOps Insights",
  component: FinOpsInsightsScreen,
  parameters: { layout: "fullscreen" },
  args: {
    capabilities: ROLE_CAPABILITIES.finops_analyst,
    windowDays: 30,
    onWindowDaysChange: fn(),
    insights: SAMPLE_INSIGHTS,
    metering: SAMPLE_METERING,
    onRefresh: fn(),
    onExportFocus: fn(async () => undefined),
  },
  render: (args) => (
    <ShellStory path="/usage/finops" defaultAssistantHidden>
      <FinOpsInsightsScreen {...args} />
    </ShellStory>
  ),
} satisfies Meta<typeof FinOpsInsightsScreen>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("heading", { name: "FinOps Insights & FOCUS 1.1" }),
    ).toBeInTheDocument();
    await expect(canvas.getByText("11.7 days")).toBeInTheDocument();
    await userEvent.click(
      canvas.getByRole("button", { name: "Export FOCUS 1.1 CSV" }),
    );
  },
};

export const ViewerRestricted: Story = {
  args: {
    capabilities: ROLE_CAPABILITIES.viewer,
  },
};

export const Loading: Story = {
  args: {
    insights: null,
    loading: true,
  },
};
