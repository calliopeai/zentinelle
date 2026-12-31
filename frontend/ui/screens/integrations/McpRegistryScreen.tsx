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
  Tag,
} from "@calliopelabs/ui";
import {
  AlertTriangleIcon,
  CheckCircle2Icon,
  LockIcon,
  RefreshCwIcon,
  ServerIcon,
  ShieldAlertIcon,
  ShieldCheckIcon,
} from "lucide-react";
import * as React from "react";

import {
  verifyMcpManifestJson,
  type McpDriftStatus,
  type McpManifestVerificationResult,
  type McpServerRecord,
  type McpToolDescriptor,
} from "@/lib/mcp-registry";
import { CopyField } from "../../shared/CopyField";

export interface McpRegistryScreenProps {
  servers: readonly McpServerRecord[];
  loading?: boolean;
  error?: { message: string } | null;
  canMutate?: boolean;
  onRefresh?: () => void;
  onPinManifest?: (
    server: McpServerRecord,
    digest: string,
    tools: readonly McpToolDescriptor[],
  ) => Promise<void>;
  onToggleStrictPin?: (
    server: McpServerRecord,
    strict: boolean,
  ) => Promise<void>;
}

type DriftFilter = "all" | McpDriftStatus;

const DRIFT_FILTERS: readonly { value: DriftFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "pinned", label: "Pinned" },
  { value: "drift", label: "Drift" },
  { value: "unpinned", label: "Unpinned" },
];

function driftTone(status: McpDriftStatus): "ok" | "error" | "warn" {
  if (status === "pinned") return "ok";
  if (status === "drift") return "error";
  return "warn";
}

function driftLabel(status: McpDriftStatus): string {
  if (status === "pinned") return "Pinned";
  if (status === "drift") return "Rug-pull drift";
  return "Unpinned";
}

function shortDigest(digest: string | null): string {
  if (!digest) return "Not pinned";
  return digest.length > 20
    ? `${digest.slice(0, 12)}…${digest.slice(-8)}`
    : digest;
}

function ToolAnnotationTags({ tool }: { tool: McpToolDescriptor }) {
  const ann = tool.annotations;
  if (!ann) {
    return <Tag>Unannotated</Tag>;
  }
  const tags: React.ReactNode[] = [];
  if (ann.readOnlyHint) {
    tags.push(
      <StatusBadge key="ro" tone="ok">
        Read-only
      </StatusBadge>,
    );
  }
  if (ann.destructiveHint) {
    tags.push(
      <StatusBadge key="dest" tone="error">
        Destructive
      </StatusBadge>,
    );
  }
  if (ann.openWorldHint) {
    tags.push(
      <StatusBadge key="ow" tone="warn">
        Open-world
      </StatusBadge>,
    );
  }
  if (ann.idempotentHint) {
    tags.push(<Tag key="idem">Idempotent</Tag>);
  }
  if (tags.length === 0) {
    return <Tag>Standard</Tag>;
  }
  return <div className="flex flex-wrap gap-1.5">{tags}</div>;
}

/**
 * MCP Server & Tool Registry with `tools/list` SHA-256 manifest digest pinning,
 * rug-pull drift detection, and MCP tool annotation inspection.
 */
export function McpRegistryScreen({
  servers,
  loading,
  error,
  canMutate = false,
  onRefresh,
  onPinManifest,
  onToggleStrictPin,
}: McpRegistryScreenProps) {
  const [search, setSearch] = React.useState("");
  const [driftFilter, setDriftFilter] = React.useState<DriftFilter>("all");
  const [selectedId, setSelectedId] = React.useState<string | null>(
    servers[0]?.id ?? null,
  );
  const [manifestInput, setManifestInput] = React.useState("");
  const [verification, setVerification] =
    React.useState<McpManifestVerificationResult | null>(null);
  const [busyAction, setBusyAction] = React.useState<string | null>(null);
  const [actionNotice, setActionNotice] = React.useState<string | null>(null);
  const [actionError, setActionError] = React.useState<string | null>(null);

  const filteredServers = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return servers.filter((server) => {
      if (driftFilter !== "all" && server.driftStatus !== driftFilter) {
        return false;
      }
      if (!q) return true;
      return (
        server.name.toLowerCase().includes(q) ||
        server.agentId.toLowerCase().includes(q) ||
        server.upstreamUrl.toLowerCase().includes(q) ||
        server.tools.some((t) => t.name.toLowerCase().includes(q))
      );
    });
  }, [servers, search, driftFilter]);

  const selectedServer =
    servers.find((s) => s.id === selectedId) ?? filteredServers[0] ?? null;

  const pinnedCount = servers.filter((s) => s.driftStatus === "pinned").length;
  const driftCount = servers.filter((s) => s.driftStatus === "drift").length;
  const riskyToolCount = servers.reduce(
    (sum, s) =>
      sum +
      s.tools.filter(
        (t) => t.annotations?.destructiveHint || t.annotations?.openWorldHint,
      ).length,
    0,
  );

  async function handleVerifyManifest() {
    if (!selectedServer) return;
    setActionError(null);
    setActionNotice(null);
    const result = await verifyMcpManifestJson(
      manifestInput,
      selectedServer.pinnedDigest,
    );
    setVerification(result);
  }

  async function handlePinDigest(
    server: McpServerRecord,
    digest: string,
    tools: readonly McpToolDescriptor[],
  ) {
    if (!onPinManifest) return;
    setBusyAction("pin");
    setActionError(null);
    setActionNotice(null);
    try {
      await onPinManifest(server, digest, tools);
      setActionNotice(
        `Pinned SHA-256 manifest digest for ${server.name} (${shortDigest(digest)}).`,
      );
      setVerification(null);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Failed to pin manifest digest.",
      );
    } finally {
      setBusyAction(null);
    }
  }

  async function handleToggleStrict(server: McpServerRecord) {
    if (!onToggleStrictPin) return;
    setBusyAction("strict");
    setActionError(null);
    setActionNotice(null);
    try {
      await onToggleStrictPin(server, !server.strictDigestPin);
      setActionNotice(
        !server.strictDigestPin
          ? `Strict digest enforcement enabled for ${server.name} (HTTP 403 / -32004 on drift).`
          : `Switched ${server.name} to warn-only digest pin mode.`,
      );
    } catch (err) {
      setActionError(
        err instanceof Error
          ? err.message
          : "Failed to update strict digest enforcement.",
      );
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <PageFrame
      crumbs={[
        { label: "Settings", href: "/settings" },
        { label: "Integrations", href: "/settings/astrolift" },
        { label: "MCP Registry" },
      ]}
      title="MCP Server Registry"
      description="Registered Model Context Protocol servers, canonical tools/list SHA-256 manifest pins, rug-pull drift detection, and tool safety annotations."
      primaryAction={
        onRefresh ? (
          <Button variant="outline" onClick={onRefresh} disabled={loading}>
            <RefreshCwIcon className="mr-2 size-4" />
            Refresh
          </Button>
        ) : undefined
      }
      filters={
        <div className="flex flex-wrap items-center gap-3">
          <Input
            aria-label="Search MCP servers or tools"
            placeholder="Search servers, upstreams, or tools…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-64"
          />
          <Segmented
            label="Filter by manifest pin status"
            value={driftFilter}
            options={DRIFT_FILTERS}
            onValueChange={setDriftFilter}
          />
        </div>
      }
    >
      {error ? (
        <ErrorState
          title="Could not load MCP registry"
          error={error}
          onRetry={onRefresh}
        />
      ) : loading ? (
        <LoadingState label="Loading MCP servers" variant="page" />
      ) : servers.length === 0 ? (
        <EmptyState
          icon={<ServerIcon />}
          title="No MCP servers registered"
          description="Register an MCP server endpoint (agent_type = mcp) or configure MCP_UPSTREAMS on the Zentinelle gateway to start pinning tools/list SHA-256 manifests."
          actionHref="/agents"
          actionLabel="Open Agents"
        />
      ) : (
        <div className="space-y-6">
          <StatGrid>
            <Stat
              label="Registered MCP servers"
              value={String(servers.length)}
            />
            <Stat
              label="Pinned manifests"
              value={String(pinnedCount)}
              hint={`${servers.length - pinnedCount} unpinned or drifted`}
            />
            <Stat
              label="Rug-pull drift alerts"
              value={String(driftCount)}
              hint={
                driftCount > 0
                  ? "Schema hash diverged from pin"
                  : "All pinned digests match"
              }
            />
            <Stat
              label="High-risk tools"
              value={String(riskyToolCount)}
              hint="Destructive or open-world hints"
            />
          </StatGrid>

          {actionNotice ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-700 dark:text-emerald-300"
            >
              <CheckCircle2Icon className="size-4 shrink-0" />
              <span>{actionNotice}</span>
            </div>
          ) : null}

          {actionError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-sm text-destructive"
            >
              <AlertTriangleIcon className="size-4 shrink-0" />
              <span>{actionError}</span>
            </div>
          ) : null}

          <Section
            title="Registered MCP servers"
            description="Select a server to inspect its pinned SHA-256 manifest digest, tool annotations, or verify a live tools/list payload."
          >
            {filteredServers.length === 0 ? (
              <Panel>
                <p className="text-sm text-muted-foreground">
                  No MCP servers match the current filter.
                </p>
              </Panel>
            ) : (
              <Panel className="overflow-x-auto p-0">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-border text-xs font-medium text-muted-foreground">
                      <th className="px-4 py-3">Server</th>
                      <th className="px-4 py-3">Upstream / Proxy</th>
                      <th className="px-4 py-3">Pinned SHA-256</th>
                      <th className="px-4 py-3">Drift status</th>
                      <th className="px-4 py-3">Enforcement</th>
                      <th className="px-4 py-3 text-right">Tools</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredServers.map((server) => {
                      const isSelected = selectedServer?.id === server.id;
                      return (
                        <tr
                          key={server.id}
                          className={`border-b border-border last:border-b-0 transition-colors ${
                            isSelected ? "bg-muted/60" : "hover:bg-muted/30"
                          }`}
                        >
                          <td className="px-4 py-3">
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedId(server.id);
                                setVerification(null);
                                setActionNotice(null);
                                setActionError(null);
                              }}
                              className="text-left font-medium underline-offset-2 hover:underline"
                            >
                              {server.name}
                            </button>
                            <div className="font-mono text-xs text-muted-foreground">
                              {server.agentId}
                            </div>
                          </td>
                          <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                            {server.upstreamUrl}
                          </td>
                          <td className="px-4 py-3 font-mono text-xs">
                            {shortDigest(server.pinnedDigest)}
                          </td>
                          <td className="px-4 py-3">
                            <StatusBadge tone={driftTone(server.driftStatus)}>
                              {driftLabel(server.driftStatus)}
                            </StatusBadge>
                          </td>
                          <td className="px-4 py-3">
                            <Tag>
                              {server.strictDigestPin
                                ? "Strict (403 / -32004)"
                                : "Warn header"}
                            </Tag>
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-xs">
                            {server.tools.length}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </Panel>
            )}
          </Section>

          {selectedServer ? (
            <Section
              title={`Manifest inspector: ${selectedServer.name}`}
              description="Compare pinned vs. observed canonical tools/list digests and audit tool safety annotations."
            >
              <div className="grid gap-4 lg:grid-cols-2">
                <Panel className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {selectedServer.driftStatus === "drift" ? (
                        <ShieldAlertIcon className="size-5 text-destructive" />
                      ) : (
                        <ShieldCheckIcon className="size-5 text-emerald-600" />
                      )}
                      <h3 className="text-sm font-semibold">
                        Manifest digest pin
                      </h3>
                    </div>
                    <StatusBadge tone={driftTone(selectedServer.driftStatus)}>
                      {driftLabel(selectedServer.driftStatus)}
                    </StatusBadge>
                  </div>

                  <CopyField
                    label="Pinned SHA-256 digest (X-Zentinelle-MCP-Digest)"
                    value={
                      selectedServer.pinnedDigest ?? "No digest pinned yet"
                    }
                  />

                  {selectedServer.driftStatus === "drift" &&
                  selectedServer.observedDigest ? (
                    <div className="space-y-2 rounded-md border border-destructive/40 bg-destructive/5 p-3">
                      <p className="text-xs font-medium text-destructive">
                        Observed digest differs from pin — possible tool
                        rug-pull or unapproved schema change.
                      </p>
                      <CopyField
                        label="Observed SHA-256 digest"
                        value={selectedServer.observedDigest}
                      />
                    </div>
                  ) : null}

                  <div className="flex flex-wrap gap-2 pt-1">
                    {canMutate &&
                    onPinManifest &&
                    selectedServer.observedDigest &&
                    selectedServer.driftStatus !== "pinned" ? (
                      <Button
                        onClick={() =>
                          handlePinDigest(
                            selectedServer,
                            selectedServer.observedDigest!,
                            selectedServer.tools,
                          )
                        }
                        disabled={busyAction !== null}
                      >
                        <LockIcon className="mr-2 size-4" />
                        {selectedServer.driftStatus === "drift"
                          ? "Approve & re-pin observed digest"
                          : "Pin observed digest"}
                      </Button>
                    ) : null}

                    {canMutate && onToggleStrictPin ? (
                      <Button
                        variant="outline"
                        onClick={() => handleToggleStrict(selectedServer)}
                        disabled={busyAction !== null}
                      >
                        {selectedServer.strictDigestPin
                          ? "Switch to warn mode"
                          : "Enable strict pin (HTTP 403)"}
                      </Button>
                    ) : null}
                  </div>
                </Panel>

                <Panel className="space-y-3">
                  <h3 className="text-sm font-semibold">
                    Verify or pin a tools/list manifest
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    Paste a JSON-RPC 2.0 <code>tools/list</code> response (or a{" "}
                    <code>tools</code> array) to compute the exact canonical
                    SHA-256 digest enforced by the Go gateway (
                    <code>gateway/mcp.go</code>).
                  </p>
                  <Field id="mcp-manifest-json" label="tools/list JSON payload">
                    <textarea
                      id="mcp-manifest-json"
                      rows={5}
                      value={manifestInput}
                      onChange={(e) => setManifestInput(e.target.value)}
                      placeholder='{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"list_issues","annotations":{"readOnlyHint":true}}]}}'
                      className="w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-ring"
                    />
                  </Field>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      onClick={handleVerifyManifest}
                      disabled={!manifestInput.trim()}
                    >
                      Compute &amp; verify SHA-256
                    </Button>
                    {canMutate &&
                    onPinManifest &&
                    verification?.valid &&
                    verification.digest ? (
                      <Button
                        onClick={() =>
                          handlePinDigest(
                            selectedServer,
                            verification.digest,
                            verification.tools,
                          )
                        }
                        disabled={busyAction !== null}
                      >
                        Pin computed digest
                      </Button>
                    ) : null}
                  </div>

                  {verification ? (
                    verification.valid ? (
                      <div
                        role="status"
                        className="space-y-1.5 rounded-md border border-border bg-muted/40 p-3 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">
                            Computed digest ({verification.toolCount}{" "}
                            {verification.toolCount === 1 ? "tool" : "tools"})
                          </span>
                          {verification.matchesPin === true ? (
                            <StatusBadge tone="ok">Matches pin</StatusBadge>
                          ) : verification.matchesPin === false ? (
                            <StatusBadge tone="error">
                              Digest mismatch (drift)
                            </StatusBadge>
                          ) : (
                            <StatusBadge tone="warn">No prior pin</StatusBadge>
                          )}
                        </div>
                        <div className="break-all font-mono text-muted-foreground">
                          {verification.digest}
                        </div>
                      </div>
                    ) : (
                      <div
                        role="alert"
                        className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
                      >
                        {verification.error}
                      </div>
                    )
                  ) : null}
                </Panel>
              </div>

              <Panel className="mt-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">
                    Tool annotations ({selectedServer.tools.length})
                  </h3>
                  <span className="text-xs text-muted-foreground">
                    MCP safety hints: read-only, destructive, open-world
                  </span>
                </div>
                {selectedServer.tools.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    No tool descriptors recorded yet. Verify and pin a{" "}
                    <code>tools/list</code> manifest above to inspect tool
                    annotations.
                  </p>
                ) : (
                  <div className="divide-y divide-border">
                    {selectedServer.tools.map((tool) => (
                      <div
                        key={tool.name}
                        className="flex flex-wrap items-start justify-between gap-3 py-3 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="font-mono text-sm font-medium">
                            {tool.name}
                          </div>
                          {tool.description ? (
                            <p className="mt-0.5 text-xs text-muted-foreground">
                              {tool.description}
                            </p>
                          ) : null}
                        </div>
                        <ToolAnnotationTags tool={tool} />
                      </div>
                    ))}
                  </div>
                )}
              </Panel>
            </Section>
          ) : null}
        </div>
      )}
    </PageFrame>
  );
}
