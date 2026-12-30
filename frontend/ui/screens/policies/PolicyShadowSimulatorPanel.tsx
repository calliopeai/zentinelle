import {
  Button,
  Field,
  Panel,
  Section,
  Stat,
  StatusBadge,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "@calliopelabs/ui";
import {
  CheckIcon,
  CopyIcon,
  DownloadIcon,
  GitCompareIcon,
  PlayIcon,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import type { CreatePolicyInput } from "@/graphql/policies/types";
import {
  buildDraftManifest,
  diffPolicyManifest,
  exportPolicyManifest,
  renderManifestYamlPreview,
  simulatePolicyManifest,
  type PolicyManifest,
  type PolicyManifestDiffResponse,
  type PolicyManifestSimulateResponse,
  type PolicySimulationScenario,
} from "@/lib/policy-gitops";

export interface PolicyGitOpsClient {
  simulate: (
    manifest: PolicyManifest,
    scenarios: PolicySimulationScenario[],
  ) => Promise<PolicyManifestSimulateResponse>;
  diff: (manifest: PolicyManifest) => Promise<PolicyManifestDiffResponse>;
  exportManifest: (format: "json" | "yaml") => Promise<string>;
}

export const defaultPolicyGitOpsClient: PolicyGitOpsClient = {
  simulate: (manifest, scenarios) => simulatePolicyManifest(manifest, scenarios),
  diff: (manifest) => diffPolicyManifest(manifest),
  exportManifest: (format) => exportPolicyManifest(format),
};

export interface PolicyShadowSimulatorPanelProps {
  draft: CreatePolicyInput;
  client?: PolicyGitOpsClient;
}

const DEFAULT_SCENARIOS: PolicySimulationScenario[] = [
  {
    action: "llm_call",
    agent_type: "support-bot",
    context: { model: "gpt-4o", estimated_cost_usd: 0.45 },
  },
  {
    action: "tool_call",
    agent_type: "support-bot",
    context: { tool: "shell_exec", args: { cmd: "rm -rf /tmp" } },
  },
  {
    action: "data_access",
    agent_type: "support-bot",
    context: { content: "Customer SSN 123-45-6789", classification: "pii" },
  },
];

function computeSimulationDeltas(result: PolicyManifestSimulateResponse) {
  let newlyBlocked = 0;
  let newlyAllowed = 0;
  let warningsBefore = 0;
  let warningsAfter = 0;
  for (const item of result.results) {
    if (item.before.allowed && !item.after.allowed) newlyBlocked += 1;
    if (!item.before.allowed && item.after.allowed) newlyAllowed += 1;
    warningsBefore += item.before.warnings.length;
    warningsAfter += item.after.warnings.length;
  }
  return {
    newlyBlocked,
    newlyAllowed,
    warningsDelta: warningsAfter - warningsBefore,
    warningsAfter,
  };
}

/**
 * Shadow Simulator & Policy-as-Code GitOps Preview panel (#589).
 * Lets operators shadow-simulate a draft policy against sample or historical
 * scenarios, inspect allow/block/warning deltas, diff against active tenant
 * policies, and copy/download Policy-as-Code YAML/JSON before saving.
 */
export function PolicyShadowSimulatorPanel({
  draft,
  client = defaultPolicyGitOpsClient,
}: PolicyShadowSimulatorPanelProps) {
  const t = useTranslations("policies.shadowSimulator");
  const [scenariosText, setScenariosText] = React.useState(() =>
    JSON.stringify(DEFAULT_SCENARIOS, null, 2),
  );
  const [scenarioError, setScenarioError] = React.useState<string | null>(null);
  const [simulating, setSimulating] = React.useState(false);
  const [simResult, setSimResult] =
    React.useState<PolicyManifestSimulateResponse | null>(null);
  const [simFailure, setSimFailure] = React.useState<string | null>(null);

  const [format, setFormat] = React.useState<"yaml" | "json">("yaml");
  const [diffing, setDiffing] = React.useState(false);
  const [diffResult, setDiffResult] =
    React.useState<PolicyManifestDiffResponse | null>(null);
  const [diffFailure, setDiffFailure] = React.useState<string | null>(null);
  const [exporting, setExporting] = React.useState(false);
  const [exportedText, setExportedText] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);

  const manifest = React.useMemo(() => buildDraftManifest(draft), [draft]);
  const previewText = React.useMemo(
    () =>
      exportedText ??
      (format === "yaml"
        ? renderManifestYamlPreview(manifest)
        : JSON.stringify(manifest, null, 2)),
    [exportedText, format, manifest],
  );

  const appendSampleScenario = (sample: PolicySimulationScenario) => {
    try {
      const parsed = JSON.parse(scenariosText || "[]");
      const list = Array.isArray(parsed) ? parsed : [];
      setScenariosText(JSON.stringify([...list, sample], null, 2));
      setScenarioError(null);
    } catch {
      setScenariosText(JSON.stringify([sample], null, 2));
      setScenarioError(null);
    }
  };

  const runSimulation = async () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(scenariosText || "[]");
    } catch {
      setScenarioError(t("invalidScenarios"));
      return;
    }
    if (
      !Array.isArray(parsed) ||
      parsed.some(
        (item) =>
          !item ||
          typeof item !== "object" ||
          typeof (item as { action?: unknown }).action !== "string" ||
          !(item as { action: string }).action.trim(),
      )
    ) {
      setScenarioError(t("invalidScenarios"));
      return;
    }
    setScenarioError(null);
    setSimFailure(null);
    setSimulating(true);
    try {
      const response = await client.simulate(
        manifest,
        parsed as PolicySimulationScenario[],
      );
      setSimResult(response);
    } catch (failure) {
      setSimFailure(
        failure instanceof Error ? failure.message : String(failure),
      );
    } finally {
      setSimulating(false);
    }
  };

  const runDiff = async () => {
    setDiffFailure(null);
    setDiffing(true);
    try {
      const response = await client.diff(manifest);
      setDiffResult(response);
    } catch (failure) {
      setDiffFailure(
        failure instanceof Error ? failure.message : String(failure),
      );
    } finally {
      setDiffing(false);
    }
  };

  const runExportTenant = async () => {
    setDiffFailure(null);
    setExporting(true);
    try {
      const body = await client.exportManifest(format);
      setExportedText(body);
    } catch (failure) {
      setDiffFailure(
        failure instanceof Error ? failure.message : String(failure),
      );
    } finally {
      setExporting(false);
    }
  };

  const copyPreview = async () => {
    try {
      await navigator.clipboard?.writeText(previewText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const downloadPreview = () => {
    if (typeof URL.createObjectURL !== "function") return;
    const ext = format === "yaml" ? "yaml" : "json";
    const mime =
      format === "yaml" ? "application/x-yaml" : "application/json";
    const blob = new Blob([previewText], { type: mime });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `zentinelle-policy-draft.${ext}`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  };

  const deltas = simResult ? computeSimulationDeltas(simResult) : null;

  return (
    <Section title={t("title")} description={t("description")}>
      <Panel>
        <Tabs defaultValue="simulate">
          <TabsList aria-label={t("tabsLabel")}>
            <TabsTrigger value="simulate">{t("simulateTab")}</TabsTrigger>
            <TabsTrigger value="gitops">{t("gitopsTab")}</TabsTrigger>
          </TabsList>

          <TabsContent value="simulate" className="mt-4 flex flex-col gap-4">
            <Field
              label={t("scenariosLabel")}
              hint={t("scenariosHint")}
              error={scenarioError ?? undefined}
            >
              <Textarea
                rows={7}
                className="min-h-28 py-2 font-mono text-xs"
                value={scenariosText}
                onChange={(e) => setScenariosText(e.target.value)}
              />
            </Field>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                disabled={simulating}
                onClick={() => void runSimulation()}
              >
                <PlayIcon className="size-3.5" aria-hidden />
                {simulating ? t("runningSimulation") : t("runSimulation")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  appendSampleScenario({
                    action: "llm_call",
                    agent_type: "research-agent",
                    context: { model: "claude-3-7-sonnet", tokens: 4096 },
                  })
                }
              >
                {t("addSamplePrompt")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  appendSampleScenario({
                    action: "tool_call",
                    agent_type: "ops-agent",
                    context: { tool: "db_drop", args: { table: "users" } },
                  })
                }
              >
                {t("addSampleTool")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() =>
                  appendSampleScenario({
                    action: "content_scan",
                    agent_type: "support-bot",
                    context: {
                      content: "api_key=sk-live-1234567890",
                      classification: "secret",
                    },
                  })
                }
              >
                {t("addSamplePii")}
              </Button>
            </div>

            {simFailure && (
              <p className="text-sm text-destructive" role="alert">
                {simFailure}
              </p>
            )}

            {simResult && deltas && (
              <div className="flex flex-col gap-3" aria-live="polite">
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                  <Stat
                    label={t("totalScenarios")}
                    value={String(simResult.total_scenarios)}
                  />
                  <Stat
                    label={t("changedDecisions")}
                    value={String(simResult.changed_count)}
                    tone={simResult.changed_count > 0 ? "warn" : undefined}
                  />
                  <Stat
                    label={t("newlyBlocked")}
                    value={String(deltas.newlyBlocked)}
                    tone={deltas.newlyBlocked > 0 ? "error" : undefined}
                  />
                  <Stat
                    label={t("newlyAllowed")}
                    value={String(deltas.newlyAllowed)}
                    tone={deltas.newlyAllowed > 0 ? "ok" : undefined}
                  />
                  <Stat
                    label={t("warningsDelta")}
                    value={`${deltas.warningsDelta >= 0 ? "+" : ""}${deltas.warningsDelta}`}
                  />
                </div>

                <ul className="flex flex-col divide-y rounded-md border">
                  {simResult.results.map((item, idx) => (
                    <li
                      key={`${item.scenario.action}-${idx}`}
                      className="flex flex-col gap-1.5 px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-medium">
                          {item.scenario.action}
                          {item.scenario.agent_type
                            ? ` · ${item.scenario.agent_type}`
                            : ""}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-muted-foreground">
                            {t("beforeLabel")}:
                          </span>
                          <StatusBadge
                            tone={item.before.allowed ? "ok" : "error"}
                          >
                            {item.before.decision}
                          </StatusBadge>
                          <span aria-hidden>→</span>
                          <span className="text-muted-foreground">
                            {t("afterLabel")}:
                          </span>
                          <StatusBadge
                            tone={item.after.allowed ? "ok" : "error"}
                          >
                            {item.after.decision}
                          </StatusBadge>
                          <StatusBadge tone={item.changed ? "warn" : "muted"}>
                            {item.changed
                              ? t("changedBadge")
                              : t("unchangedBadge")}
                          </StatusBadge>
                        </div>
                      </div>
                      {(item.after.reasons.length > 0 ||
                        item.after.warnings.length > 0) && (
                        <div className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                          {item.after.reasons.map((reason) => (
                            <span key={reason} className="text-destructive">
                              {reason}
                            </span>
                          ))}
                          {item.after.warnings.map((warning) => (
                            <span key={warning}>{warning}</span>
                          ))}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </TabsContent>

          <TabsContent value="gitops" className="mt-4 flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={diffing}
                  onClick={() => void runDiff()}
                >
                  <GitCompareIcon className="size-3.5" aria-hidden />
                  {diffing ? t("previewingDiff") : t("previewDiff")}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={exporting}
                  onClick={() => void runExportTenant()}
                >
                  {exporting ? t("exportingTenant") : t("exportTenant")}
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  variant={format === "yaml" ? "default" : "outline"}
                  onClick={() => {
                    setFormat("yaml");
                    setExportedText(null);
                  }}
                >
                  YAML
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={format === "json" ? "default" : "outline"}
                  onClick={() => {
                    setFormat("json");
                    setExportedText(null);
                  }}
                >
                  JSON
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void copyPreview()}
                >
                  {copied ? (
                    <CheckIcon className="size-3.5" aria-hidden />
                  ) : (
                    <CopyIcon className="size-3.5" aria-hidden />
                  )}
                  {copied ? t("copiedManifest") : t("copyManifest")}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={downloadPreview}
                >
                  <DownloadIcon className="size-3.5" aria-hidden />
                  {t("downloadManifest")}
                </Button>
              </div>
            </div>

            {diffFailure && (
              <p className="text-sm text-destructive" role="alert">
                {diffFailure}
              </p>
            )}

            {diffResult ? (
              <div className="flex flex-col gap-3">
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Stat
                    label={t("created")}
                    value={String(diffResult.diff.create.length)}
                    tone={diffResult.diff.create.length ? "ok" : undefined}
                  />
                  <Stat
                    label={t("updated")}
                    value={String(diffResult.diff.update.length)}
                    tone={diffResult.diff.update.length ? "warn" : undefined}
                  />
                  <Stat
                    label={t("unchanged")}
                    value={String(diffResult.diff.unchanged.length)}
                  />
                  <Stat
                    label={t("orphans")}
                    value={String(diffResult.diff.orphan.length)}
                  />
                </div>
                {diffResult.diff.update.length > 0 && (
                  <ul className="flex flex-col divide-y rounded-md border">
                    {diffResult.diff.update.map((entry) => (
                      <li
                        key={entry.name}
                        className="flex flex-col gap-1 px-3 py-2 text-xs"
                      >
                        <span className="font-mono font-medium">
                          {entry.name}
                        </span>
                        {Object.entries(entry.changes).map(([field, delta]) => (
                          <div
                            key={field}
                            className="font-mono text-[11px] text-muted-foreground"
                          >
                            {field}: {JSON.stringify(delta.before)} →{" "}
                            <span className="text-foreground">
                              {JSON.stringify(delta.after)}
                            </span>
                          </div>
                        ))}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{t("noDiffYet")}</p>
            )}

            <pre
              data-testid="policy-manifest-preview"
              className="max-h-72 overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs"
            >
              {previewText}
            </pre>
          </TabsContent>
        </Tabs>
      </Panel>
    </Section>
  );
}
