import { UIProvider } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import type { CreatePolicyInput } from "@/graphql/policies/types";
import messages from "@/messages/en.json";

import {
  PolicyShadowSimulatorPanel,
  type PolicyGitOpsClient,
} from "./PolicyShadowSimulatorPanel";

function wrap(ui: React.ReactNode) {
  return (
    <NextIntlClientProvider locale="en" messages={messages}>
      <UIProvider>{ui}</UIProvider>
    </NextIntlClientProvider>
  );
}

const draftPolicy: CreatePolicyInput = {
  name: "Block shell execution",
  description: "Prevent destructive shell calls",
  policyType: "tool_permission",
  scopeType: "organization",
  config: { denied_tools: ["shell_exec"] },
  priority: 100,
  enforcement: "enforce",
  action: "block",
  enabled: true,
};

describe("PolicyShadowSimulatorPanel", () => {
  it("runs shadow simulation and displays allow/block/warning deltas", async () => {
    const user = userEvent.setup();
    const client: PolicyGitOpsClient = {
      simulate: vi.fn().mockResolvedValue({
        total_scenarios: 2,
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
              warnings: ["[Audit] PII warning"],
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
              reasons: ["Block shell execution: shell_exec denied"],
              warnings: [],
              policies_evaluated: [],
            },
            changed: true,
          },
        ],
      }),
      diff: vi.fn().mockResolvedValue({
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
          orphan: [],
        },
      }),
      exportManifest: vi.fn().mockResolvedValue("version: '1'\npolicies: []\n"),
    };

    render(
      wrap(
        <PolicyShadowSimulatorPanel draft={draftPolicy} client={client} />,
      ),
    );

    await user.click(
      screen.getByRole("button", { name: "Run shadow simulation" }),
    );
    expect(client.simulate).toHaveBeenCalledTimes(1);
    expect(
      await screen.findByText("Block shell execution: shell_exec denied"),
    ).toBeInTheDocument();
    expect(screen.getByText("+1")).toBeInTheDocument();

    // Switch to GitOps diff & export tab
    await user.click(
      screen.getByRole("tab", { name: "GitOps diff & export" }),
    );
    expect(screen.getByTestId("policy-manifest-preview")).toHaveTextContent(
      "name: Block shell execution",
    );

    // Toggle to JSON format
    await user.click(screen.getByRole("button", { name: "JSON" }));
    expect(screen.getByTestId("policy-manifest-preview")).toHaveTextContent(
      '"policy_type": "tool_permission"',
    );

    // Preview GitOps diff
    await user.click(
      screen.getByRole("button", { name: "Preview GitOps diff" }),
    );
    expect(client.diff).toHaveBeenCalledTimes(1);
    expect(
      await screen.findByText(/enforcement: "audit" →/),
    ).toBeInTheDocument();
  });

  it("validates malformed scenario JSON before calling simulate", async () => {
    const user = userEvent.setup();
    const simulate = vi.fn();
    const client: PolicyGitOpsClient = {
      simulate,
      diff: vi.fn(),
      exportManifest: vi.fn(),
    };

    render(
      wrap(
        <PolicyShadowSimulatorPanel draft={draftPolicy} client={client} />,
      ),
    );

    const textarea = screen.getByRole("textbox", {
      name: "Test scenarios (JSON)",
    });
    await user.clear(textarea);
    await user.type(textarea, "not-valid-json");
    await user.click(
      screen.getByRole("button", { name: "Run shadow simulation" }),
    );

    expect(simulate).not.toHaveBeenCalled();
    expect(
      screen.getByText(
        "Scenarios must be a valid JSON array of objects with an action field.",
      ),
    ).toBeInTheDocument();
  });
});
