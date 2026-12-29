import type { Meta, StoryObj } from "@storybook/react-vite";
import { fn } from "storybook/test";

import { ShellStory } from "../storybook/ShellStory";
import {
  OnboardingWizardScreen,
  type OnboardingWizardScreenProps,
} from "./OnboardingWizardScreen";

const meta = {
  title: "Onboarding/Wizard",
  component: OnboardingWizardScreen,
  parameters: { layout: "fullscreen" },
} satisfies Meta<typeof OnboardingWizardScreen>;
export default meta;

type Story = StoryObj<typeof meta>;

function wizardStory(
  overrides: Partial<OnboardingWizardScreenProps> = {},
): Story {
  return {
    args: {
      onApply: fn(),
      onReset: fn(),
      ...overrides,
    },
    render: (args) => (
      <ShellStory path="/onboarding" role="admin" defaultAssistantHidden>
        <OnboardingWizardScreen {...args} />
      </ShellStory>
    ),
  };
}

export const Step1Compliance: Story = wizardStory({
  initialStep: 1,
});

export const Step3Budget: Story = wizardStory({
  initialStep: 3,
  initialPlan: {
    compliancePack: "eu_ai_act_annex_iii",
    providers: ["anthropic", "bedrock", "openai"],
    monthlyBudgetUsd: 2500,
    alertThresholdPercent: 80,
    autoDowngrade: true,
  },
});

export const Step5Review: Story = wizardStory({
  initialStep: 5,
  initialPlan: {
    compliancePack: "soc2",
    providers: ["anthropic", "openai", "google"],
    monthlyBudgetUsd: 10000,
    alertThresholdPercent: 85,
    autoDowngrade: true,
    piiMode: "pseudonymize",
    toolApprovalMode: "require_approval",
  },
});

export const Applying: Story = wizardStory({
  initialStep: 5,
  status: "applying",
  initialPlan: {
    compliancePack: "owasp_agentic",
    providers: ["anthropic", "openai"],
    monthlyBudgetUsd: 2500,
    alertThresholdPercent: 80,
    autoDowngrade: true,
    piiMode: "pseudonymize",
    toolApprovalMode: "require_approval",
  },
});

export const AppliedSuccess: Story = wizardStory({
  initialStep: 5,
  status: "applied",
  initialPlan: {
    compliancePack: "owasp_agentic",
    providers: ["anthropic", "openai"],
    monthlyBudgetUsd: 2500,
    alertThresholdPercent: 80,
    autoDowngrade: true,
    piiMode: "pseudonymize",
    toolApprovalMode: "require_approval",
  },
  result: {
    packName: "OWASP Agentic Top 10",
    packVersion: "1.0.0",
    policiesCreated: 7,
    policiesUpdated: 1,
    budgetPolicyName: "Monthly AI Budget Baseline",
  },
});

export const ErrorState: Story = wizardStory({
  initialStep: 5,
  status: "error",
  error:
    "ActivateCompliancePack failed: organization does not have permission to activate compliance packs.",
});
