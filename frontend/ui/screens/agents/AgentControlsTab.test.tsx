import { UIProvider } from "@calliopelabs/ui";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import messages from "@/messages/en.json";

import { AgentControlsTab, type AgentControlData } from "./AgentControlsTab";

function wrap(ui: React.ReactNode) {
  return (
    <NextIntlClientProvider locale="en" messages={messages}>
      <UIProvider>{ui}</UIProvider>
    </NextIntlClientProvider>
  );
}

const sampleData: AgentControlData = {
  agent: {
    agent_id: "support-bot",
    status: "active",
    tools: ["search_kb", "create_ticket", "shell_exec"],
    model_routes: ["anthropic/claude-3-7-sonnet"],
    data_access: ["kb/*"],
    authority: ["support:write"],
    budget: { daily_usd: 25 },
    containment: { denied_tools: ["shell_exec"] },
  },
  policies: [],
  incidents: [],
  decision_traces: [],
};

describe("AgentControlsTab containment, kill-switch & runaway loop check", () => {
  it("submits contain_tools with toggled and custom denied tools", async () => {
    const user = userEvent.setup();
    const onAction = vi.fn().mockResolvedValue(undefined);

    render(
      wrap(
        <AgentControlsTab
          agentName="support-bot"
          state="ready"
          data={sampleData}
          onAction={onAction}
        />,
      ),
    );

    // Toggle registered tool "create_ticket" to denied
    await user.click(
      screen.getByRole("button", {
        name: "Toggle containment for create_ticket",
      }),
    );

    // Add custom tool "db_drop"
    await user.type(
      screen.getByRole("textbox", { name: "Custom denied tool names" }),
      "db_drop",
    );
    await user.click(screen.getByRole("button", { name: "Add" }));

    // Apply tool containment
    await user.click(
      screen.getByRole("button", { name: "Apply tool containment" }),
    );

    expect(onAction).toHaveBeenCalledWith("contain_tools", {
      denied_tools: ["create_ticket", "db_drop", "shell_exec"],
    });
  });

  it("triggers kill-switch actions (QUARANTINE / REVOKE_KEY / STOP)", async () => {
    const user = userEvent.setup();
    const onAction = vi.fn().mockResolvedValue(undefined);

    render(
      wrap(
        <AgentControlsTab
          agentName="support-bot"
          state="ready"
          data={sampleData}
          onAction={onAction}
        />,
      ),
    );

    await user.click(screen.getByRole("button", { name: "Revoke key" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Revoke key" }),
    );
    expect(onAction).toHaveBeenCalledWith("revoke");
  });

  it("runs runaway loop check and escalates to contain_tools", async () => {
    const user = userEvent.setup();
    const onAction = vi.fn().mockResolvedValue(undefined);
    const onLoopCheck = vi.fn().mockResolvedValue({
      is_loop: true,
      recommended_action: "contain",
      total_calls: 5,
      signals: [
        {
          type: "identical_repeat",
          tool: "search_kb",
          count: 5,
          threshold: 4,
          detail:
            "Tool 'search_kb' invoked 5 times with identical arguments (threshold 4).",
        },
      ],
    });

    render(
      wrap(
        <AgentControlsTab
          agentName="support-bot"
          state="ready"
          data={sampleData}
          onAction={onAction}
          onLoopCheck={onLoopCheck}
        />,
      ),
    );

    await user.click(screen.getByRole("button", { name: "Run loop check" }));
    expect(onLoopCheck).toHaveBeenCalledTimes(1);
    expect(await screen.findByText("Loop detected")).toBeInTheDocument();
    expect(screen.getByText("identical_repeat")).toBeInTheDocument();

    // Escalate to contain offending tool
    await user.click(
      screen.getByRole("button", { name: "Contain offending tools" }),
    );
    expect(onAction).toHaveBeenCalledWith("contain_tools", {
      denied_tools: ["search_kb", "shell_exec"],
    });
  });
});
