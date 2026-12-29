"use client";

import {
  Button,
  DefinitionList,
  ErrorState,
  Field,
  Input,
  PageFrame,
  Section,
  StatusBadge,
  Switch,
  useUI,
} from "@calliopelabs/ui";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  CheckCircle2Icon,
  CheckIcon,
  CpuIcon,
  DollarSignIcon,
  LockIcon,
  ShieldCheckIcon,
  WrenchIcon,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

export type CompliancePackId =
  | "owasp_agentic"
  | "iso_42001"
  | "eu_ai_act"
  | "eu_ai_act_annex_iii"
  | "soc2"
  | "hipaa"
  | "gdpr"
  | "nist_ai_rmf";

export type ModelProviderId =
  | "anthropic"
  | "bedrock"
  | "openai"
  | "google"
  | "azure_openai"
  | "openrouter"
  | "vllm"
  | "ollama";

export type PiiProtectionMode = "audit" | "pseudonymize" | "block";

export type ToolApprovalMode =
  "auto_allow" | "require_approval" | "strict_contain";

export type OnboardingStepNumber = 1 | 2 | 3 | 4 | 5;

export interface OnboardingPlan {
  compliancePack: CompliancePackId;
  providers: ModelProviderId[];
  monthlyBudgetUsd: number;
  alertThresholdPercent: number;
  autoDowngrade: boolean;
  piiMode: PiiProtectionMode;
  toolApprovalMode: ToolApprovalMode;
}

export interface OnboardingApplyResult {
  packName?: string | null;
  packVersion?: string | null;
  policiesCreated: number;
  policiesUpdated?: number;
  budgetPolicyName?: string | null;
}

export type OnboardingWizardStatus = "idle" | "applying" | "applied" | "error";

export interface OnboardingWizardScreenProps {
  /** Starting step (1-5); useful for Storybook states and deep links. */
  initialStep?: OnboardingStepNumber;
  /** Initial values to seed the wizard with. */
  initialPlan?: Partial<OnboardingPlan>;
  /** Current submission lifecycle state controlled by the caller. */
  status?: OnboardingWizardStatus;
  /** Summary returned after `onApply` completes. */
  result?: OnboardingApplyResult | null;
  /** Error message shown when `status === "error"`. */
  error?: string | null;
  /** Called on Step 5 when the user clicks Apply Baseline. */
  onApply: (plan: OnboardingPlan) => void | Promise<void>;
  /** Optional reset handler shown on the applied success view. */
  onReset?: () => void;
  /** Destination for the post-apply dashboard button. Defaults to `/dashboard`. */
  dashboardHref?: string;
}

export const COMPLIANCE_PACKS: readonly CompliancePackId[] = [
  "owasp_agentic",
  "iso_42001",
  "eu_ai_act",
  "eu_ai_act_annex_iii",
  "soc2",
  "hipaa",
  "gdpr",
  "nist_ai_rmf",
] as const;

export const MODEL_PROVIDERS: readonly ModelProviderId[] = [
  "anthropic",
  "bedrock",
  "openai",
  "google",
  "azure_openai",
  "openrouter",
  "vllm",
  "ollama",
] as const;

export const BUDGET_PRESETS = [500, 2500, 10000] as const;

export const PII_MODES: readonly PiiProtectionMode[] = [
  "audit",
  "pseudonymize",
  "block",
] as const;

export const TOOL_APPROVAL_MODES: readonly ToolApprovalMode[] = [
  "auto_allow",
  "require_approval",
  "strict_contain",
] as const;

export const DEFAULT_ONBOARDING_PLAN: OnboardingPlan = {
  compliancePack: "owasp_agentic",
  providers: ["anthropic", "openai"],
  monthlyBudgetUsd: 2500,
  alertThresholdPercent: 80,
  autoDowngrade: true,
  piiMode: "pseudonymize",
  toolApprovalMode: "require_approval",
};

const STEPS: readonly {
  number: OnboardingStepNumber;
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
}[] = [
  { number: 1, icon: ShieldCheckIcon },
  { number: 2, icon: CpuIcon },
  { number: 3, icon: DollarSignIcon },
  { number: 4, icon: LockIcon },
  { number: 5, icon: WrenchIcon },
];

function formatUsdWhole(amount: number): string {
  if (!Number.isFinite(amount) || amount < 0) return "0";
  return Math.round(amount).toLocaleString("en-US");
}

/**
 * 5-Question Governance Onboarding Wizard: pure presentational/controlled
 * screen with zero Apollo or Next router imports. Walks an admin through
 * selecting a compliance pack, allowed model providers, monthly budget &
 * auto-downgrade policy, PII handling, and high-risk tool approvals, with a
 * live Governance Plan Summary sidebar before applying.
 */
export function OnboardingWizardScreen({
  initialStep = 1,
  initialPlan,
  status = "idle",
  result = null,
  error = null,
  onApply,
  onReset,
  dashboardHref = "/dashboard",
}: OnboardingWizardScreenProps) {
  const { Link } = useUI();
  const t = useTranslations("onboarding.wizard");

  const [step, setStep] = React.useState<OnboardingStepNumber>(initialStep);
  const [plan, setPlan] = React.useState<OnboardingPlan>(() => ({
    ...DEFAULT_ONBOARDING_PLAN,
    ...initialPlan,
    providers: initialPlan?.providers
      ? [...initialPlan.providers]
      : [...DEFAULT_ONBOARDING_PLAN.providers],
  }));

  const applying = status === "applying";
  const budgetInvalid =
    !Number.isFinite(plan.monthlyBudgetUsd) || plan.monthlyBudgetUsd <= 0;
  const thresholdInvalid =
    !Number.isFinite(plan.alertThresholdPercent) ||
    plan.alertThresholdPercent < 1 ||
    plan.alertThresholdPercent > 100;
  const providersInvalid = plan.providers.length === 0;

  const canAdvance =
    !applying &&
    (step !== 2 || !providersInvalid) &&
    (step !== 3 || (!budgetInvalid && !thresholdInvalid));

  const canApply =
    !applying && !providersInvalid && !budgetInvalid && !thresholdInvalid;

  function toggleProvider(provider: ModelProviderId) {
    setPlan((current) => {
      const exists = current.providers.includes(provider);
      return {
        ...current,
        providers: exists
          ? current.providers.filter((item) => item !== provider)
          : [...current.providers, provider],
      };
    });
  }

  function handleBack() {
    if (step > 1 && !applying) {
      setStep((step - 1) as OnboardingStepNumber);
    }
  }

  function handleNext() {
    if (step < 5 && canAdvance) {
      setStep((step + 1) as OnboardingStepNumber);
    }
  }

  function handleApply() {
    if (!canApply) return;
    void onApply({
      ...plan,
      providers: [...plan.providers],
    });
  }

  const summaryItems = [
    {
      term: t("summary.compliance"),
      description: t(`packs.${plan.compliancePack}.label`),
    },
    {
      term: t("summary.providers"),
      description:
        plan.providers.length > 0
          ? plan.providers.map((id) => t(`providers.${id}.label`)).join(", ")
          : t("summary.noProviders"),
    },
    {
      term: t("summary.budget"),
      description: (
        <div className="flex flex-col gap-0.5">
          <span>
            {t("summary.budgetValue", {
              amount: formatUsdWhole(plan.monthlyBudgetUsd),
              threshold: plan.alertThresholdPercent,
            })}
          </span>
          <span className="text-xs text-muted-foreground">
            {plan.autoDowngrade
              ? t("summary.downgradeOn")
              : t("summary.downgradeOff")}
          </span>
        </div>
      ),
    },
    {
      term: t("summary.pii"),
      description: t(`pii.${plan.piiMode}.label`),
    },
    {
      term: t("summary.approvals"),
      description: t(`approvals.${plan.toolApprovalMode}.label`),
    },
  ];

  if (status === "applied") {
    const packLabel =
      result?.packName || t(`packs.${plan.compliancePack}.label`);
    const createdCount = result?.policiesCreated ?? 1;
    const updatedCount = result?.policiesUpdated ?? 0;

    return (
      <PageFrame title={t("title")} description={t("description")}>
        <div className="mx-auto max-w-3xl space-y-6">
          <div className="rounded-lg border bg-card p-6 shadow-xs">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="flex items-start gap-3">
                <CheckCircle2Icon
                  className="mt-0.5 size-6 shrink-0 text-emerald-500"
                  aria-hidden
                />
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-semibold">
                      {t("applied.title")}
                    </h2>
                    <StatusBadge tone="ok">{t("applied.badge")}</StatusBadge>
                  </div>
                  <p className="text-sm text-muted-foreground">
                    {t("applied.description")}
                  </p>
                </div>
              </div>
            </div>

            <div className="mt-6 border-t pt-6">
              <DefinitionList
                columns={2}
                items={[
                  {
                    term: t("applied.packLabel"),
                    description: result?.packVersion
                      ? `${packLabel} (v${result.packVersion})`
                      : packLabel,
                  },
                  {
                    term: t("applied.policiesCreatedLabel"),
                    description: t("applied.policiesCount", {
                      count: createdCount,
                    }),
                  },
                  ...(updatedCount > 0
                    ? [
                        {
                          term: t("applied.policiesUpdatedLabel"),
                          description: t("applied.policiesCount", {
                            count: updatedCount,
                          }),
                        },
                      ]
                    : []),
                  ...(result?.budgetPolicyName
                    ? [
                        {
                          term: t("applied.budgetPolicyLabel"),
                          description: result.budgetPolicyName,
                        },
                      ]
                    : []),
                ]}
              />
            </div>

            <div className="mt-6 border-t pt-6">
              <h3 className="mb-3 text-sm font-medium">{t("summary.title")}</h3>
              <DefinitionList columns={2} items={summaryItems} />
            </div>

            <div className="mt-6 flex flex-wrap items-center gap-3 border-t pt-6">
              <Button asChild>
                <Link href={dashboardHref}>{t("actions.goToDashboard")}</Link>
              </Button>
              {onReset && (
                <Button variant="outline" onClick={onReset}>
                  {t("actions.runAgain")}
                </Button>
              )}
            </div>
          </div>
        </div>
      </PageFrame>
    );
  }

  return (
    <PageFrame title={t("title")} description={t("description")}>
      <div className="space-y-6">
        <nav aria-label={t("stepsNavLabel")}>
          <ol className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {STEPS.map(({ number, icon: Icon }) => {
              const isCurrent = number === step;
              const isComplete = number < step;
              return (
                <li key={number}>
                  <button
                    type="button"
                    disabled={applying}
                    aria-current={isCurrent ? "step" : undefined}
                    onClick={() => setStep(number)}
                    className={`flex w-full items-center gap-2 rounded-md border px-3 py-2 text-left text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 ${
                      isCurrent
                        ? "border-primary bg-primary/10 text-foreground"
                        : isComplete
                          ? "border-border bg-muted/40 text-foreground hover:bg-muted/70"
                          : "border-border bg-card text-muted-foreground hover:bg-muted/40"
                    }`}
                  >
                    <span
                      className={`flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                        isCurrent
                          ? "bg-primary text-primary-foreground"
                          : isComplete
                            ? "bg-emerald-600 text-white"
                            : "bg-muted text-muted-foreground"
                      }`}
                      aria-hidden
                    >
                      {isComplete ? (
                        <CheckIcon className="size-3" aria-hidden />
                      ) : (
                        number
                      )}
                    </span>
                    <Icon
                      className="hidden size-3.5 shrink-0 sm:block"
                      aria-hidden
                    />
                    <span className="truncate">
                      {t(`steps.${number}.short`)}
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        </nav>

        {status === "error" && error && (
          <ErrorState
            title={t("error.title")}
            error={error}
            onRetry={canApply ? handleApply : undefined}
          />
        )}

        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div className="rounded-lg border bg-card p-6 shadow-xs">
            <div className="mb-6 space-y-1">
              <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                {t("stepCounter", { current: step, total: 5 })}
              </p>
              <h2 className="text-lg font-semibold">
                {t(`steps.${step}.title`)}
              </h2>
              <p className="text-sm text-muted-foreground">
                {t(`steps.${step}.description`)}
              </p>
            </div>

            {step === 1 && (
              <div
                role="radiogroup"
                aria-label={t("packs.groupLabel")}
                className="grid gap-3 sm:grid-cols-2"
              >
                {COMPLIANCE_PACKS.map((packId) => {
                  const selected = plan.compliancePack === packId;
                  return (
                    <button
                      key={packId}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={applying}
                      onClick={() =>
                        setPlan((current) => ({
                          ...current,
                          compliancePack: packId,
                        }))
                      }
                      className={`flex flex-col gap-1.5 rounded-md border p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 ${
                        selected
                          ? "border-primary bg-primary/10"
                          : "border-border bg-background hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-medium text-foreground">
                          {t(`packs.${packId}.label`)}
                        </span>
                        <StatusBadge tone={selected ? "info" : "muted"}>
                          {t(`packs.${packId}.tag`)}
                        </StatusBadge>
                      </div>
                      <span className="text-xs text-muted-foreground">
                        {t(`packs.${packId}.description`)}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}

            {step === 2 && (
              <div className="space-y-4">
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span>
                    {t("providers.selectedCount", {
                      count: plan.providers.length,
                    })}
                  </span>
                  {providersInvalid && (
                    <span className="text-destructive" role="alert">
                      {t("providers.selectHint")}
                    </span>
                  )}
                </div>
                <div
                  role="group"
                  aria-label={t("providers.groupLabel")}
                  className="grid gap-3 sm:grid-cols-2"
                >
                  {MODEL_PROVIDERS.map((providerId) => {
                    const selected = plan.providers.includes(providerId);
                    return (
                      <button
                        key={providerId}
                        type="button"
                        aria-pressed={selected}
                        disabled={applying}
                        onClick={() => toggleProvider(providerId)}
                        className={`flex items-start justify-between gap-3 rounded-md border p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 ${
                          selected
                            ? "border-primary bg-primary/10"
                            : "border-border bg-background hover:bg-muted/40"
                        }`}
                      >
                        <div className="flex flex-col gap-1">
                          <span className="text-sm font-medium text-foreground">
                            {t(`providers.${providerId}.label`)}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {t(`providers.${providerId}.description`)}
                          </span>
                        </div>
                        <span
                          className={`mt-0.5 flex size-5 shrink-0 items-center justify-center rounded border ${
                            selected
                              ? "border-primary bg-primary text-primary-foreground"
                              : "border-input bg-background"
                          }`}
                          aria-hidden
                        >
                          {selected && (
                            <CheckIcon className="size-3" aria-hidden />
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {step === 3 && (
              <div className="space-y-6">
                <div className="space-y-2">
                  <p className="text-xs font-medium text-muted-foreground">
                    {t("budget.presetsLabel")}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {BUDGET_PRESETS.map((preset) => {
                      const active = plan.monthlyBudgetUsd === preset;
                      return (
                        <Button
                          key={preset}
                          type="button"
                          size="sm"
                          variant={active ? "default" : "outline"}
                          disabled={applying}
                          aria-pressed={active}
                          onClick={() =>
                            setPlan((current) => ({
                              ...current,
                              monthlyBudgetUsd: preset,
                            }))
                          }
                        >
                          {t("budget.presetAmount", {
                            amount: formatUsdWhole(preset),
                          })}
                        </Button>
                      );
                    })}
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <Field
                    label={t("budget.customLabel")}
                    hint={t("budget.customHint")}
                    error={budgetInvalid ? t("budget.customInvalid") : null}
                  >
                    <Input
                      type="number"
                      min={1}
                      step={50}
                      disabled={applying}
                      value={plan.monthlyBudgetUsd}
                      onChange={(event) =>
                        setPlan((current) => ({
                          ...current,
                          monthlyBudgetUsd: Number(event.target.value),
                        }))
                      }
                    />
                  </Field>

                  <Field
                    label={t("budget.alertThresholdLabel")}
                    hint={t("budget.alertThresholdHint")}
                    error={
                      thresholdInvalid
                        ? t("budget.alertThresholdInvalid")
                        : null
                    }
                  >
                    <Input
                      type="number"
                      min={1}
                      max={100}
                      step={5}
                      disabled={applying}
                      value={plan.alertThresholdPercent}
                      onChange={(event) =>
                        setPlan((current) => ({
                          ...current,
                          alertThresholdPercent: Number(event.target.value),
                        }))
                      }
                    />
                  </Field>
                </div>

                <Field
                  label={t("budget.autoDowngradeLabel")}
                  hint={t("budget.autoDowngradeHint")}
                  orientation="horizontal"
                  className="rounded-md border p-4"
                >
                  <Switch
                    checked={plan.autoDowngrade}
                    disabled={applying}
                    onCheckedChange={(autoDowngrade) =>
                      setPlan((current) => ({ ...current, autoDowngrade }))
                    }
                  />
                </Field>
              </div>
            )}

            {step === 4 && (
              <div
                role="radiogroup"
                aria-label={t("pii.groupLabel")}
                className="flex flex-col gap-3"
              >
                {PII_MODES.map((mode) => {
                  const selected = plan.piiMode === mode;
                  return (
                    <button
                      key={mode}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={applying}
                      onClick={() =>
                        setPlan((current) => ({ ...current, piiMode: mode }))
                      }
                      className={`flex items-start justify-between gap-3 rounded-md border p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 ${
                        selected
                          ? "border-primary bg-primary/10"
                          : "border-border bg-background hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex flex-col gap-1">
                        <span className="text-sm font-medium text-foreground">
                          {t(`pii.${mode}.label`)}
                        </span>
                        <span className="text-xs text-muted-foreground">
                          {t(`pii.${mode}.description`)}
                        </span>
                      </div>
                      <span
                        className={`mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border ${
                          selected
                            ? "border-primary bg-primary"
                            : "border-input bg-background"
                        }`}
                        aria-hidden
                      >
                        {selected && (
                          <span className="size-1.5 rounded-full bg-primary-foreground" />
                        )}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}

            {step === 5 && (
              <div
                role="radiogroup"
                aria-label={t("approvals.groupLabel")}
                className="flex flex-col gap-3"
              >
                {TOOL_APPROVAL_MODES.map((mode) => {
                  const selected = plan.toolApprovalMode === mode;
                  return (
                    <button
                      key={mode}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      disabled={applying}
                      onClick={() =>
                        setPlan((current) => ({
                          ...current,
                          toolApprovalMode: mode,
                        }))
                      }
                      className={`flex items-start justify-between gap-3 rounded-md border p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 ${
                        selected
                          ? "border-primary bg-primary/10"
                          : "border-border bg-background hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex flex-col gap-1">
                        <span className="text-sm font-medium text-foreground">
                          {t(`approvals.${mode}.label`)}
                        </span>
                        <span className="text-xs text-muted-foreground">
                          {t(`approvals.${mode}.description`)}
                        </span>
                      </div>
                      <span
                        className={`mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border ${
                          selected
                            ? "border-primary bg-primary"
                            : "border-input bg-background"
                        }`}
                        aria-hidden
                      >
                        {selected && (
                          <span className="size-1.5 rounded-full bg-primary-foreground" />
                        )}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}

            <div className="mt-8 flex items-center justify-between border-t pt-4">
              <Button
                type="button"
                variant="outline"
                disabled={step === 1 || applying}
                onClick={handleBack}
              >
                <ArrowLeftIcon aria-hidden />
                {t("actions.back")}
              </Button>

              {step < 5 ? (
                <Button
                  type="button"
                  disabled={!canAdvance}
                  onClick={handleNext}
                >
                  {t("actions.next")}
                  <ArrowRightIcon aria-hidden />
                </Button>
              ) : (
                <Button
                  type="button"
                  disabled={!canApply}
                  aria-busy={applying}
                  onClick={handleApply}
                >
                  <ShieldCheckIcon aria-hidden />
                  {applying ? t("actions.applying") : t("actions.apply")}
                </Button>
              )}
            </div>
          </div>

          <aside
            aria-label={t("summary.title")}
            className="h-fit rounded-lg border bg-card p-5 shadow-xs"
          >
            <Section
              title={t("summary.title")}
              description={t("summary.description")}
            >
              <DefinitionList columns={1} items={summaryItems} />
            </Section>
          </aside>
        </div>
      </div>
    </PageFrame>
  );
}
