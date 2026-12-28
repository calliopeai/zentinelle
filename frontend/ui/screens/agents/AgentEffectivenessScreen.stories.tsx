import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import {
  degradedEffectiveness,
  effectiveness,
  ineffectiveEffectiveness,
  insufficientEffectiveness,
} from "../../storybook/fixtures/agents";
import { AgentEffectivenessScreen } from "./AgentEffectivenessScreen";

/** Effectiveness: deterministic scorecard for one agent over 24h, 7d or 30d. */
const meta = {
  title: "Screens/Agents/Tabs/Effectiveness",
  component: AgentEffectivenessScreen,
  args: {
    period: "24",
    onPeriodChange: fn(),
    data: effectiveness,
    loading: false,
    onRetry: fn(),
  },
} satisfies Meta<typeof AgentEffectivenessScreen>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Effective: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText("91.4")).toBeInTheDocument();
    await expect(canvas.getByText("Effective")).toBeInTheDocument();
    await userEvent.click(canvas.getByRole("radio", { name: "7d" }));
    await expect(args.onPeriodChange).toHaveBeenCalledWith("168");
  },
};

export const Degraded: Story = {
  args: { data: degradedEffectiveness },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText("Degraded")).toBeInTheDocument();
    await expect(canvas.getByText("2 thrashing sessions")).toBeInTheDocument();
    await expect(canvas.getByText("max_turns")).toBeInTheDocument();
  },
};

export const Ineffective: Story = {
  args: { data: ineffectiveEffectiveness },
};

export const InsufficientData: Story = {
  args: { data: insufficientEffectiveness },
};

export const Loading: Story = {
  args: { loading: true, data: null },
};

export const LoadFailed: Story = {
  args: {
    data: null,
    error: { message: "Effectiveness could not be loaded." },
  },
};

export const Narrow: Story = {
  args: { data: degradedEffectiveness },
  decorators: [
    (Story) => (
      <div className="w-192">
        <Story />
      </div>
    ),
  ],
};
