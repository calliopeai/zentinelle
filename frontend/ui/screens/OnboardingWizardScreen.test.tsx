import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import en from "@/messages/en.json";

import {
  OnboardingWizardScreen,
  type OnboardingPlan,
  type OnboardingWizardScreenProps,
} from "./OnboardingWizardScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

function renderWizard(props: Partial<OnboardingWizardScreenProps> = {}) {
  const onApply = props.onApply ?? vi.fn();
  const utils = render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <OnboardingWizardScreen onApply={onApply} {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
  return { ...utils, onApply };
}

describe("OnboardingWizardScreen", () => {
  it("steps through all 5 questions and submits the expected OnboardingPlan", async () => {
    const user = userEvent.setup();
    const onApply = vi.fn();
    renderWizard({ onApply });

    // Step 1: Compliance Baseline
    expect(screen.getByText("Step 1 of 5")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /HIPAA/i }));
    await user.click(screen.getByRole("button", { name: /Next/i }));

    // Step 2: Model Providers (defaults: anthropic, openai -> toggle openai off, bedrock on)
    expect(screen.getByText("Step 2 of 5")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^OpenAI/i }));
    await user.click(screen.getByRole("button", { name: /^Amazon Bedrock/i }));
    await user.click(screen.getByRole("button", { name: /Next/i }));

    // Step 3: Monthly Budget & Downgrade
    expect(screen.getByText("Step 3 of 5")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "$10,000" }));
    const thresholdInput = screen.getByLabelText(/Soft-alert threshold/i);
    await user.clear(thresholdInput);
    await user.type(thresholdInput, "75");
    await user.click(screen.getByRole("switch"));
    await user.click(screen.getByRole("button", { name: /Next/i }));

    // Step 4: Data Protection & PII
    expect(screen.getByText("Step 4 of 5")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /^Block/i }));
    await user.click(screen.getByRole("button", { name: /Next/i }));

    // Step 5: High-Risk Tool Approvals & Submit
    expect(screen.getByText("Step 5 of 5")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Strict contain/i }));
    await user.click(screen.getByRole("button", { name: /Apply baseline/i }));

    const expected: OnboardingPlan = {
      compliancePack: "hipaa",
      providers: ["anthropic", "bedrock"],
      monthlyBudgetUsd: 10000,
      alertThresholdPercent: 75,
      autoDowngrade: false,
      piiMode: "block",
      toolApprovalMode: "strict_contain",
    };
    expect(onApply).toHaveBeenCalledTimes(1);
    expect(onApply).toHaveBeenCalledWith(expected);
  });

  it("disables applying while status is applying", () => {
    renderWizard({ initialStep: 5, status: "applying" });
    const button = screen.getByRole("button", { name: /Applying baseline/i });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
  });

  it("renders the applied state with created policy summary and dashboard link", () => {
    renderWizard({
      initialStep: 5,
      status: "applied",
      result: {
        packName: "OWASP Agentic Top 10",
        packVersion: "1.0.0",
        policiesCreated: 6,
        budgetPolicyName: "Monthly AI Budget Baseline",
      },
    });

    expect(screen.getByText("Governance baseline applied")).toBeInTheDocument();
    expect(screen.getByText("6 policies")).toBeInTheDocument();
    expect(screen.getByText("Monthly AI Budget Baseline")).toBeInTheDocument();
    const dashboardLink = screen.getByRole("link", {
      name: /Go to dashboard/i,
    });
    expect(dashboardLink).toHaveAttribute("href", "/dashboard");
  });

  it("renders the error state with the failure message", () => {
    renderWizard({
      initialStep: 5,
      status: "error",
      error: "GraphQL mutation failed: permission denied",
    });

    expect(
      screen.getByText("Could not apply governance baseline"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("GraphQL mutation failed: permission denied"),
    ).toBeInTheDocument();
  });
});
