"use client";

import {
  Button,
  EmptyState,
  ErrorState,
  Field,
  Input,
  LoadingState,
  PageFrame,
  Panel,
  Section,
  Segmented,
  Stat,
  StatGrid,
  StatusBadge,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Tag,
} from "@calliopelabs/ui";
import {
  AlertTriangleIcon,
  CheckCircle2Icon,
  DownloadIcon,
  ExternalLinkIcon,
  FileJsonIcon,
  LockIcon,
  RefreshCwIcon,
  ShieldCheckIcon,
  UserCheckIcon,
} from "lucide-react";
import * as React from "react";

import {
  getComponentProperty,
  triggerJsonDownload,
  type CycloneDxAiBom,
  type CycloneDxComponent,
  type GdprDsarBundle,
  type WormAuditCheckpoint,
} from "@/lib/ai-bom-assurance";
import { canExportAuditLogs } from "@/ui/product";
import { CopyField } from "../../shared/CopyField";

export type AssuranceTab = "aibom" | "worm" | "dsar";

export interface AiBomAssuranceScreenProps {
  capabilities: readonly string[];
  windowDays: number;
  onWindowDaysChange: (days: number) => void;
  bom: CycloneDxAiBom | null;
  bomLoading?: boolean;
  bomError?: { message: string } | null;
  checkpoint: WormAuditCheckpoint | null;
  checkpointHistory?: readonly WormAuditCheckpoint[];
  checkpointLoading?: boolean;
  checkpointError?: { message: string } | null;
  defaultTab?: AssuranceTab;
  onRefreshBom?: () => void;
  onDownloadBom?: () => void;
  onVerifyCheckpoint?: () => Promise<void> | void;
  onExportDsar?: (userId: string) => Promise<GdprDsarBundle>;
  onDownloadDsar?: (userId: string, bundle: GdprDsarBundle) => void;
}

type ComponentFilter = "all" | "models" | "agents" | "mcp" | "policies";

const WINDOW_OPTIONS: readonly { value: string; label: string }[] = [
  { value: "7", label: "7d" },
  { value: "30", label: "30d" },
  { value: "90", label: "90d" },
  { value: "365", label: "365d" },
];

const COMPONENT_FILTERS: readonly { value: ComponentFilter; label: string }[] =
  [
    { value: "all", label: "All" },
    { value: "models", label: "Models" },
    { value: "agents", label: "Agents" },
    { value: "mcp", label: "MCP tools" },
    { value: "policies", label: "Policies" },
  ];

function classifyComponent(comp: CycloneDxComponent): ComponentFilter {
  const kind = getComponentProperty(comp, "zentinelle:kind");
  const agentType = getComponentProperty(comp, "zentinelle:agent_type");
  if (kind === "llm_model" || comp.type === "machine-learning-model") {
    return "models";
  }
  if (kind === "governance_policy" || comp.type === "service") {
    return "policies";
  }
  if (agentType === "mcp" || comp["bom-ref"].includes("mcp")) {
    return "mcp";
  }
  return "agents";
}

function shortHash(hash: string | null | undefined): string {
  if (!hash) return "—";
  return hash.length > 20 ? `${hash.slice(0, 12)}…${hash.slice(-8)}` : hash;
}

/**
 * Unified Compliance Assurance screen:
 * 1. Live CycloneDX 1.6 AI-BOM viewer + 1-click JSON export
 * 2. WORM Audit Checkpoint verifier & anchor history
 * 3. GDPR Article 15 DSAR subject data export (gated by `canExportAuditLogs`)
 */
export function AiBomAssuranceScreen({
  capabilities,
  windowDays,
  onWindowDaysChange,
  bom,
  bomLoading,
  bomError,
  checkpoint,
  checkpointHistory = [],
  checkpointLoading,
  checkpointError,
  defaultTab = "aibom",
  onRefreshBom,
  onDownloadBom,
  onVerifyCheckpoint,
  onExportDsar,
  onDownloadDsar,
}: AiBomAssuranceScreenProps) {
  const [tab, setTab] = React.useState<AssuranceTab>(defaultTab);
  const [componentFilter, setComponentFilter] =
    React.useState<ComponentFilter>("all");
  const [componentSearch, setComponentSearch] = React.useState("");
  const [subjectId, setSubjectId] = React.useState("");
  const [dsarLoading, setDsarLoading] = React.useState(false);
  const [dsarError, setDsarError] = React.useState<string | null>(null);
  const [dsarBundle, setDsarBundle] = React.useState<GdprDsarBundle | null>(
    null,
  );

  const allowDsarExport = canExportAuditLogs(capabilities);

  const components = React.useMemo(() => bom?.components ?? [], [bom]);

  const counts = React.useMemo(() => {
    let models = 0;
    let agents = 0;
    let mcp = 0;
    let policies = 0;
    let sbomRefs = 0;
    for (const comp of components) {
      const bucket = classifyComponent(comp);
      if (bucket === "models") models += 1;
      else if (bucket === "mcp") mcp += 1;
      else if (bucket === "policies") policies += 1;
      else agents += 1;
      sbomRefs += comp.externalReferences?.length ?? 0;
    }
    return { models, agents, mcp, policies, sbomRefs };
  }, [components]);

  const filteredComponents = React.useMemo(() => {
    const q = componentSearch.trim().toLowerCase();
    return components.filter((comp) => {
      if (
        componentFilter !== "all" &&
        classifyComponent(comp) !== componentFilter
      ) {
        return false;
      }
      if (!q) return true;
      return (
        comp.name.toLowerCase().includes(q) ||
        comp["bom-ref"].toLowerCase().includes(q) ||
        (comp.supplier?.name?.toLowerCase().includes(q) ?? false) ||
        (comp.externalReferences?.some((ref) =>
          ref.url.toLowerCase().includes(q),
        ) ??
          false)
      );
    });
  }, [components, componentFilter, componentSearch]);

  const anchors = React.useMemo(() => {
    if (checkpointHistory.length > 0) return checkpointHistory;
    return checkpoint ? [checkpoint] : [];
  }, [checkpoint, checkpointHistory]);

  function handleDownloadBomClick() {
    if (onDownloadBom) {
      onDownloadBom();
      return;
    }
    if (bom) {
      triggerJsonDownload(
        `zentinelle-ai-bom-${bom.metadata.component?.name ?? "tenant"}.cdx.json`,
        bom,
      );
    }
  }

  async function handleDsarSubmit(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = subjectId.trim();
    if (!trimmed || !onExportDsar) return;
    setDsarLoading(true);
    setDsarError(null);
    try {
      const bundle = await onExportDsar(trimmed);
      setDsarBundle(bundle);
    } catch (err) {
      setDsarError(
        err instanceof Error ? err.message : "Failed to generate DSAR bundle.",
      );
    } finally {
      setDsarLoading(false);
    }
  }

  function handleDownloadDsarClick() {
    if (!dsarBundle) return;
    if (onDownloadDsar) {
      onDownloadDsar(dsarBundle.subject_id, dsarBundle);
      return;
    }
    triggerJsonDownload(
      `zentinelle-dsar-${dsarBundle.subject_id}.json`,
      dsarBundle,
    );
  }

  return (
    <PageFrame
      crumbs={[
        { label: "Risk & compliance", href: "/compliance" },
        { label: "AI-BOM & Assurance" },
      ]}
      title="AI-BOM & Cryptographic Assurance"
      description="Live CycloneDX 1.6 AI Bill of Materials, HMAC-SHA256 WORM audit checkpoints, and GDPR Article 15 DSAR subject exports."
      filters={
        <Segmented
          label="Assurance window"
          value={String(windowDays)}
          options={WINDOW_OPTIONS}
          onValueChange={(value) => onWindowDaysChange(Number(value))}
        />
      }
      primaryAction={
        bom ? (
          <Button onClick={handleDownloadBomClick}>
            <DownloadIcon className="mr-2 size-4" />
            Download CycloneDX 1.6 JSON
          </Button>
        ) : undefined
      }
    >
      <Tabs value={tab} onValueChange={(v) => setTab(v as AssuranceTab)}>
        <TabsList>
          <TabsTrigger value="aibom">CycloneDX 1.6 AI-BOM</TabsTrigger>
          <TabsTrigger value="worm">WORM Audit Checkpoints</TabsTrigger>
          <TabsTrigger value="dsar">GDPR Article 15 DSAR</TabsTrigger>
        </TabsList>

        <TabsContent value="aibom" className="mt-6 space-y-6">
          {bomError ? (
            <ErrorState
              title="Could not load CycloneDX 1.6 AI-BOM"
              error={bomError}
              onRetry={onRefreshBom}
            />
          ) : bomLoading || !bom ? (
            <LoadingState
              label="Generating CycloneDX 1.6 AI-BOM"
              variant="page"
            />
          ) : (
            <>
              <StatGrid>
                <Stat
                  label="LLM models"
                  value={String(counts.models)}
                  hint={`Observed in last ${windowDays}d`}
                />
                <Stat
                  label="AI agents"
                  value={String(counts.agents)}
                  hint="Registered fleet endpoints"
                />
                <Stat
                  label="MCP tool servers"
                  value={String(counts.mcp)}
                  hint="Model Context Protocol"
                />
                <Stat
                  label="OCI SBOM references"
                  value={String(counts.sbomRefs)}
                  hint={`${counts.policies} active policies`}
                />
              </StatGrid>

              <Panel className="flex flex-wrap items-center justify-between gap-4">
                <div className="space-y-1 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone="ok">
                      {bom.bomFormat} {bom.specVersion}
                    </StatusBadge>
                    <span className="font-mono text-muted-foreground">
                      {bom.serialNumber}
                    </span>
                  </div>
                  <p className="text-muted-foreground">
                    Generated {bom.metadata.timestamp} ·{" "}
                    {bom.metadata.component?.name}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {onRefreshBom ? (
                    <Button variant="outline" onClick={onRefreshBom}>
                      <RefreshCwIcon className="mr-2 size-4" />
                      Regenerate
                    </Button>
                  ) : null}
                  <Button variant="outline" onClick={handleDownloadBomClick}>
                    <FileJsonIcon className="mr-2 size-4" />
                    Export .cdx.json
                  </Button>
                </div>
              </Panel>

              <Section
                title="BOM components"
                description="Every model, agent endpoint, MCP server, governance policy, and linked OCI SBOM external reference."
              >
                <div className="mb-4 flex flex-wrap items-center gap-3">
                  <Input
                    aria-label="Search BOM components"
                    placeholder="Search models, agents, MCP servers, or SBOM URLs…"
                    value={componentSearch}
                    onChange={(e) => setComponentSearch(e.target.value)}
                    className="w-72"
                  />
                  <Segmented
                    label="Filter BOM components"
                    value={componentFilter}
                    options={COMPONENT_FILTERS}
                    onValueChange={setComponentFilter}
                  />
                </div>

                {filteredComponents.length === 0 ? (
                  <Panel>
                    <p className="text-sm text-muted-foreground">
                      No components match the current filter.
                    </p>
                  </Panel>
                ) : (
                  <Panel className="overflow-x-auto p-0">
                    <table className="w-full border-collapse text-left text-sm">
                      <thead>
                        <tr className="border-b border-border text-xs font-medium text-muted-foreground">
                          <th className="px-4 py-3">Component</th>
                          <th className="px-4 py-3">CycloneDX type</th>
                          <th className="px-4 py-3">Provider / Version</th>
                          <th className="px-4 py-3">Details</th>
                          <th className="px-4 py-3">OCI SBOM</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredComponents.map((comp) => {
                          const kind = getComponentProperty(
                            comp,
                            "zentinelle:kind",
                          );
                          const agentType = getComponentProperty(
                            comp,
                            "zentinelle:agent_type",
                          );
                          const cost = getComponentProperty(
                            comp,
                            "zentinelle:cost_usd_window",
                          );
                          const enforcement = getComponentProperty(
                            comp,
                            "zentinelle:enforcement",
                          );
                          const imageDigest = getComponentProperty(
                            comp,
                            "zentinelle:image_digest",
                          );
                          return (
                            <tr
                              key={comp["bom-ref"]}
                              className="border-b border-border last:border-b-0"
                            >
                              <td className="px-4 py-3">
                                <div className="font-medium">{comp.name}</div>
                                <div className="font-mono text-xs text-muted-foreground">
                                  {comp["bom-ref"]}
                                </div>
                              </td>
                              <td className="px-4 py-3">
                                <Tag>{comp.type}</Tag>
                                {agentType ? (
                                  <span className="ml-1.5 text-xs text-muted-foreground">
                                    ({agentType})
                                  </span>
                                ) : null}
                              </td>
                              <td className="px-4 py-3 text-xs text-muted-foreground">
                                {comp.supplier?.name ?? comp.version ?? "—"}
                              </td>
                              <td className="px-4 py-3 text-xs text-muted-foreground">
                                {kind === "llm_model" && cost
                                  ? `$${Number(cost).toFixed(2)} window cost`
                                  : kind === "governance_policy" && enforcement
                                    ? `Enforcement: ${enforcement}`
                                    : imageDigest
                                      ? `Image: ${shortHash(imageDigest)}`
                                      : kind || "component"}
                              </td>
                              <td className="px-4 py-3 text-xs">
                                {comp.externalReferences &&
                                comp.externalReferences.length > 0 ? (
                                  <div className="flex flex-col gap-1">
                                    {comp.externalReferences.map((ref) => (
                                      <a
                                        key={ref.url}
                                        href={ref.url}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="inline-flex items-center gap-1 font-mono text-xs text-primary underline-offset-2 hover:underline"
                                      >
                                        <span>{ref.comment || "OCI SBOM"}</span>
                                        <ExternalLinkIcon className="size-3" />
                                      </a>
                                    ))}
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground">
                                    —
                                  </span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </Panel>
                )}
              </Section>
            </>
          )}
        </TabsContent>

        <TabsContent value="worm" className="mt-6 space-y-6">
          {checkpointError ? (
            <ErrorState
              title="Could not verify WORM audit checkpoint"
              error={checkpointError}
              onRetry={() => {
                void onVerifyCheckpoint?.();
              }}
            />
          ) : checkpointLoading && !checkpoint ? (
            <LoadingState
              label="Verifying WORM hash chain checkpoint"
              variant="page"
            />
          ) : !checkpoint ? (
            <EmptyState
              icon={<ShieldCheckIcon />}
              title="No WORM checkpoint generated yet"
              description="Generate a signed HMAC-SHA256 WORM checkpoint to cryptographically verify your tenant's audit hash chain."
              secondary={
                onVerifyCheckpoint ? (
                  <Button
                    onClick={() => {
                      void onVerifyCheckpoint();
                    }}
                  >
                    Generate &amp; verify checkpoint
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <>
              <StatGrid>
                <Stat
                  label="Hash chain integrity"
                  value={checkpoint.chain_valid ? "Verified" : "Broken"}
                  hint={checkpoint.algorithm}
                />
                <Stat
                  label="Chained entries"
                  value={String(checkpoint.entry_count)}
                  hint={`Source: ${checkpoint.source}`}
                />
                <Stat
                  label="Checkpoint window"
                  value={`${checkpoint.window_days}d`}
                  hint={checkpoint.schema}
                />
                <Stat
                  label="Recorded anchors"
                  value={String(anchors.length)}
                  hint="Session verification history"
                />
              </StatGrid>

              <Section
                title="Active WORM checkpoint"
                description="Signed over the deterministic SHA-256 audit log chain for offline or regulator verification."
              >
                <Panel className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {checkpoint.chain_valid ? (
                        <CheckCircle2Icon className="size-5 text-emerald-600" />
                      ) : (
                        <AlertTriangleIcon className="size-5 text-destructive" />
                      )}
                      <StatusBadge
                        tone={checkpoint.chain_valid ? "ok" : "error"}
                      >
                        {checkpoint.chain_valid
                          ? "Chain valid & signed"
                          : "Chain verification failed"}
                      </StatusBadge>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {onVerifyCheckpoint ? (
                        <Button
                          variant="outline"
                          onClick={() => {
                            void onVerifyCheckpoint();
                          }}
                          disabled={checkpointLoading}
                        >
                          <RefreshCwIcon className="mr-2 size-4" />
                          Verify fresh checkpoint
                        </Button>
                      ) : null}
                      <Button
                        variant="outline"
                        onClick={() =>
                          triggerJsonDownload(
                            `zentinelle-worm-checkpoint-${checkpoint.window_days}d.json`,
                            checkpoint,
                          )
                        }
                      >
                        <DownloadIcon className="mr-2 size-4" />
                        Download signed JSON
                      </Button>
                    </div>
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <CopyField
                      label="Head SHA-256 hash"
                      value={checkpoint.head_hash}
                    />
                    <CopyField
                      label={`Checkpoint signature (${checkpoint.algorithm})`}
                      value={checkpoint.signature}
                    />
                    <CopyField
                      label="Genesis hash"
                      value={checkpoint.genesis_hash}
                    />
                    <CopyField
                      label="Last entry hash"
                      value={
                        checkpoint.last_entry_hash ?? "No entries in window"
                      }
                    />
                  </div>
                </Panel>
              </Section>

              <Section
                title="Anchor history"
                description="Chronological log of verified WORM checkpoints captured in this session."
              >
                <Panel className="overflow-x-auto p-0">
                  <table className="w-full border-collapse text-left text-sm">
                    <thead>
                      <tr className="border-b border-border text-xs font-medium text-muted-foreground">
                        <th className="px-4 py-3">Generated at</th>
                        <th className="px-4 py-3">Window</th>
                        <th className="px-4 py-3">Entries</th>
                        <th className="px-4 py-3">Head hash</th>
                        <th className="px-4 py-3">Signature</th>
                        <th className="px-4 py-3">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {anchors.map((anchor) => (
                        <tr
                          key={`${anchor.generated_at}-${anchor.head_hash}`}
                          className="border-b border-border last:border-b-0"
                        >
                          <td className="px-4 py-3 font-mono text-xs">
                            {anchor.generated_at}
                          </td>
                          <td className="px-4 py-3 text-xs">
                            {anchor.window_days}d ({anchor.source})
                          </td>
                          <td className="px-4 py-3 font-mono text-xs">
                            {anchor.entry_count}
                          </td>
                          <td className="px-4 py-3 font-mono text-xs">
                            {shortHash(anchor.head_hash)}
                          </td>
                          <td className="px-4 py-3 font-mono text-xs">
                            {shortHash(anchor.signature)}
                          </td>
                          <td className="px-4 py-3">
                            <StatusBadge
                              tone={anchor.chain_valid ? "ok" : "error"}
                            >
                              {anchor.chain_valid ? "Valid" : "Broken"}
                            </StatusBadge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Panel>
              </Section>
            </>
          )}
        </TabsContent>

        <TabsContent value="dsar" className="mt-6 space-y-6">
          {!allowDsarExport ? (
            <Panel className="flex items-start gap-3">
              <LockIcon className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
              <div className="space-y-1">
                <h2 className="text-sm font-semibold">
                  Audit export permission required
                </h2>
                <p className="text-sm text-muted-foreground">
                  GDPR Article 15 DSAR subject data exports require the{" "}
                  <code>export_audit</code> capability (Auditor, Operator, or
                  Admin role).
                </p>
              </div>
            </Panel>
          ) : (
            <Section
              title="GDPR Article 15 DSAR subject export"
              description="Compile all tenant-scoped telemetry events, usage metrics, and audit log entries for a data subject."
            >
              <Panel className="space-y-4">
                <form
                  onSubmit={handleDsarSubmit}
                  className="flex flex-wrap items-end gap-3"
                >
                  <div className="min-w-[260px] flex-1">
                    <Field
                      id="dsar-subject-id"
                      label="Data subject user ID"
                      hint="Matches user_identifier on events/usage and ext_user_id on audit logs."
                    >
                      <Input
                        id="dsar-subject-id"
                        placeholder="e.g. alice@acme.example or usr_12345"
                        value={subjectId}
                        onChange={(e) => setSubjectId(e.target.value)}
                      />
                    </Field>
                  </div>
                  <Button
                    type="submit"
                    disabled={!subjectId.trim() || dsarLoading}
                  >
                    <UserCheckIcon className="mr-2 size-4" />
                    {dsarLoading ? "Generating…" : "Generate DSAR bundle"}
                  </Button>
                </form>

                {dsarError ? (
                  <div
                    role="alert"
                    className="rounded-md border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-sm text-destructive"
                  >
                    {dsarError}
                  </div>
                ) : null}

                {dsarBundle ? (
                  <div className="space-y-4 border-t border-border pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold">
                          DSAR bundle ready for{" "}
                          <span className="font-mono">
                            {dsarBundle.subject_id}
                          </span>
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {dsarBundle.schema} · Generated{" "}
                          {dsarBundle.generated_at}
                        </div>
                      </div>
                      <Button onClick={handleDownloadDsarClick}>
                        <DownloadIcon className="mr-2 size-4" />
                        Download DSAR JSON
                      </Button>
                    </div>

                    <StatGrid>
                      <Stat
                        label="Total subject records"
                        value={String(dsarBundle.counts.total)}
                      />
                      <Stat
                        label="Telemetry events"
                        value={String(dsarBundle.counts.events)}
                      />
                      <Stat
                        label="Usage metrics"
                        value={String(dsarBundle.counts.usage_metrics)}
                      />
                      <Stat
                        label="Audit log entries"
                        value={String(dsarBundle.counts.audit_logs)}
                      />
                    </StatGrid>
                  </div>
                ) : null}
              </Panel>
            </Section>
          )}
        </TabsContent>
      </Tabs>
    </PageFrame>
  );
}
