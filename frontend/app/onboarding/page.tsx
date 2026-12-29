"use client";

import { useMutation } from "@apollo/client/react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { ACTIVATE_COMPLIANCE_PACK } from "@/graphql/compliance/mutations";
import { GET_COMPLIANCE_OVERVIEW } from "@/graphql/compliance/queries";
import { CREATE_POLICY } from "@/graphql/policies/mutations";
import { GET_POLICIES } from "@/graphql/policies/queries";
import type {
  CreatePolicyInput,
  CreatePolicyPayload,
} from "@/graphql/policies/types";
import {
  OnboardingWizardScreen,
  type OnboardingApplyResult,
  type OnboardingPlan,
  type OnboardingWizardStatus,
} from "@/ui/screens/OnboardingWizardScreen";

interface ActivateCompliancePackPayload {
  success: boolean | null;
  error: string | null;
  packName: string | null;
  packVersion: string | null;
  policiesCreated: number | null;
  policiesUpdated: number | null;
}

export default function OnboardingPage() {
  const t = useTranslations("onboarding.wizard.connected");
  const [status, setStatus] = React.useState<OnboardingWizardStatus>("idle");
  const [result, setResult] = React.useState<OnboardingApplyResult | null>(
    null,
  );
  const [error, setError] = React.useState<string | null>(null);

  const [activateCompliancePack] = useMutation<
    { activateCompliancePack: ActivateCompliancePackPayload },
    { packId: string }
  >(ACTIVATE_COMPLIANCE_PACK, {
    refetchQueries: [GET_COMPLIANCE_OVERVIEW, GET_POLICIES],
  });

  const [createPolicy] = useMutation<
    { createPolicy: CreatePolicyPayload },
    { input: CreatePolicyInput }
  >(CREATE_POLICY, {
    refetchQueries: [GET_POLICIES],
  });

  async function handleApply(plan: OnboardingPlan) {
    setStatus("applying");
    setError(null);

    try {
      const packResponse = await activateCompliancePack({
        variables: { packId: plan.compliancePack },
      });
      const packPayload = packResponse.data?.activateCompliancePack;
      if (!packPayload || packPayload.success === false) {
        throw new Error(packPayload?.error || t("packActivationFailed"));
      }

      const budgetPolicyName = t("budgetPolicyName");
      const budgetResponse = await createPolicy({
        variables: {
          input: {
            name: budgetPolicyName,
            description: t("budgetPolicyDescription", {
              amount: Math.round(plan.monthlyBudgetUsd).toLocaleString("en-US"),
              threshold: plan.alertThresholdPercent,
            }),
            policyType: "budget_limit",
            scopeType: "organization",
            enforcement: "enforce",
            enabled: true,
            config: {
              monthly_budget_usd: plan.monthlyBudgetUsd,
              alert_threshold_percent: plan.alertThresholdPercent,
              hard_limit: !plan.autoDowngrade,
              auto_downgrade: plan.autoDowngrade,
              allowed_providers: plan.providers,
              pii_mode: plan.piiMode,
              tool_approval_mode: plan.toolApprovalMode,
            },
          },
        },
      });
      const budgetPayload = budgetResponse.data?.createPolicy;
      if (!budgetPayload || budgetPayload.success === false) {
        throw new Error(budgetPayload?.error || t("budgetPolicyFailed"));
      }

      setResult({
        packName: packPayload.packName,
        packVersion: packPayload.packVersion,
        policiesCreated: (packPayload.policiesCreated ?? 0) + 1,
        policiesUpdated: packPayload.policiesUpdated ?? 0,
        budgetPolicyName: budgetPayload.policy?.name ?? budgetPolicyName,
      });
      setStatus("applied");
    } catch (reason) {
      setError(
        reason instanceof Error && reason.message
          ? reason.message
          : t("packActivationFailed"),
      );
      setStatus("error");
    }
  }

  function handleReset() {
    setStatus("idle");
    setResult(null);
    setError(null);
  }

  return (
    <OnboardingWizardScreen
      status={status}
      result={result}
      error={error}
      onApply={handleApply}
      onReset={handleReset}
    />
  );
}
