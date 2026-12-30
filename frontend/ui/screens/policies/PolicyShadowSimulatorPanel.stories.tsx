import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, userEvent, within } from "storybook/test";

import {
  PolicyShadowSimulatorPanel,
  type PolicyGitOpsClient,
} from "./PolicyShadowSimulatorPanel";

const mockClient: PolicyGitOpsClient = {
  simulate: async () => ({
    total_scenarios: 3,
    changed_count: 1,
    results: [
      {
        scenario: {
          action: "llm_call",
          context: { model: "gpt-4o" },
          agent_type: "support-bot",
        },
        before: {
          allowed: true,
          decision: "allow",
          reasons: [],
          warnings: [],
          policies_evaluated: [],
        },
        after: {
          allowed: true,
          decision: "allow",
          reasons: [],
          warnings: [],
          policies_evaluated: [],
        },
        changed: false,
      },
      {
        scenario: {
          action: "tool_call",
          context: { tool: "shell_exec" },
          agent_type: "support-bot",
        },
        before: {
          allowed: true,
          decision: "allow",
          reasons: [],
          warnings: [],
          policies_evaluated: [],
        },
        after: {
          allowed: false,
          decision: "deny",
          reasons: ["Tool containment: shell_exec denied"],
          warnings: [],
          policies_evaluated: [],
        },
        changed: true,
      },
    ],
  }),
  diff: async () => ({
    tenant_id: "tenant-1",
    diff: {
      create: [],
      update: [
        {
          name: "Block shell execution",
          changes: {
            enforcement: { before: "audit", after: "enforce" },
          },
        },
      ],
      unchanged: [],
      orphan: ["legacy-policy"],
    },
  }),
  exportManifest: async (format) =>
    format === "yaml"
      ? "version: '1'\npolicies:\n  - name: Block shell execution\n"
      : JSON.stringify({ version: "1", policies: [] }, null, 2),
};

const meta = {
  title: "Policies/Components/Shadow Simulator Panel",
  component: PolicyShadowSimulatorPanel,
  args: {
    draft: {
      name: "Block shell execution",
      description: "Deny destructive shell calls in production",
      policyType: "tool_permission",
      scopeType: "organization",
      config: { denied_tools: ["shell_exec"] },
      priority: 100,
      enforcement: "enforce",
      action: "block",
      enabled: true,
    },
    client: mockClient,
  },
} satisfies Meta<typeof PolicyShadowSimulatorPanel>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(
      canvas.getByRole("button", { name: "Run shadow simulation" }),
    );
    await expect(
      await canvas.findByText(/Tool containment: shell_exec denied/),
    ).toBeInTheDocument();
  },
};

export const GitOpsDiff: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(
      canvas.getByRole("tab", { name: "GitOps diff & export" }),
    );
    await userEvent.click(
      canvas.getByRole("button", { name: "Preview GitOps diff" }),
    );
    await expect(
      await canvas.findByText(/enforcement: "audit" →/),
    ).toBeInTheDocument();
  },
};
