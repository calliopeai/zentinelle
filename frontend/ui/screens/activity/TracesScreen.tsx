import {
  Button,
  DataTable,
  DefinitionList,
  PageFrame,
  StatusBadge,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  type Column,
} from "@calliopelabs/ui";
import { GitBranchIcon, RefreshCwIcon, XIcon } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import type { SessionEvidence, SessionSummary } from "@/lib/sessions";
import type { TraceDetail, TraceSpan, TraceSummary } from "@/lib/traces";

import { FilterSelect } from "../../shared/FilterSelect";
import { formatDateTime } from "../../shared/format";
import {
  useListController,
  type ListSource,
} from "../../shared/list-controller";
import { activityCrumb } from "./nav";
import { SessionEvidenceInspector } from "./SessionEvidenceInspector";

export interface TraceFilters {
  windowHours: number;
  agentId: string;
  sessionId: string;
}

export const DEFAULT_TRACE_FILTERS: TraceFilters = {
  windowHours: 24,
  agentId: "",
  sessionId: "",
};

export interface TracesScreenProps {
  traces: ListSource<TraceSummary>;
  filters: TraceFilters;
  onFiltersChange: (filters: TraceFilters) => void;
  onRefresh: () => void;
  selectedTraceId: string | null;
  selectedTrace: TraceDetail | null;
  detailLoading?: boolean;
  detailError?: string;
  onSelectTrace: (traceId: string | null) => void;
  /** Optional retained sessions from GET /api/zentinelle/v1/sessions (#500). */
  sessions?: readonly SessionSummary[];
  selectedSessionId?: string | null;
  sessionEvidence?: SessionEvidence | null;
  sessionEvidenceLoading?: boolean;
  sessionEvidenceError?: string;
  onSelectSession?: (sessionId: string | null) => void;
}

interface OrderedSpanRow {
  span: TraceSpan;
  depth: number;
}

function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "0 ms";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

function spanStatusKind(status: number | string): "ok" | "error" | "unset" {
  if (status === 2) return "error";
  if (status === 1) return "ok";
  if (typeof status === "string") {
    const lower = status.trim().toLowerCase();
    if (lower === "2" || lower === "error" || lower === "status_code_error") {
      return "error";
    }
    if (lower === "1" || lower === "ok" || lower === "status_code_ok") {
      return "ok";
    }
  }
  return "unset";
}

function buildSpanTree(spans: TraceSpan[]): OrderedSpanRow[] {
  const byId = new Map<string, TraceSpan>();
  for (const span of spans) {
    if (span.span_id) byId.set(span.span_id, span);
  }
  const children = new Map<string, TraceSpan[]>();
  const roots: TraceSpan[] = [];

  for (const span of spans) {
    const parent = span.parent_span_id;
    if (parent && byId.has(parent) && parent !== span.span_id) {
      const list = children.get(parent) ?? [];
      list.push(span);
      children.set(parent, list);
    } else {
      roots.push(span);
    }
  }

  const ordered: OrderedSpanRow[] = [];
  const visited = new Set<string>();

  function walk(span: TraceSpan, depth: number) {
    const key = span.span_id || `${span.span_name}:${span.occurred_at}`;
    if (visited.has(key)) return;
    visited.add(key);
    ordered.push({ span, depth });
    const kids = children.get(span.span_id) ?? [];
    for (const child of kids) {
      walk(child, depth + 1);
    }
  }

  for (const root of roots) {
    walk(root, 0);
  }
  for (const span of spans) {
    walk(span, 0);
  }
  return ordered;
}

function highlightAttributes(
  attrs: Record<string, unknown>,
): [string, string][] {
  return Object.entries(attrs)
    .filter(
      ([k, v]) =>
        v != null &&
        v !== "" &&
        (k.startsWith("gen_ai.") ||
          k.startsWith("openinference.") ||
          k.startsWith("llm.") ||
          k.startsWith("tool.") ||
          k === "error.type"),
    )
    .map(([k, v]) => [k, String(v)]);
}

const columns = (
  t: ReturnType<typeof useTranslations>,
): Column<TraceSummary>[] => [
  {
    id: "started",
    header: t("columns.started"),
    width: "w-44",
    cell: (row) => (
      <span className="font-mono text-xs">
        {formatDateTime(row.started_at)}
      </span>
    ),
  },
  {
    id: "trace",
    header: t("columns.trace"),
    cell: (row) => (
      <div className="flex min-w-0 flex-col">
        <span className="truncate font-medium">{row.root_span_name}</span>
        <span className="truncate font-mono text-xs text-muted-foreground">
          {row.trace_id.slice(0, 16)}
          {row.session_id ? ` · ${row.session_id}` : ""}
        </span>
      </div>
    ),
  },
  {
    id: "agent",
    header: t("columns.agent"),
    width: "w-40",
    cell: (row) => (
      <span className="block truncate font-mono text-xs">
        {row.agent_id || "–"}
      </span>
    ),
  },
  {
    id: "models",
    header: t("columns.models"),
    width: "w-44",
    cell: (row) =>
      row.models.length > 0 ? (
        <span className="block truncate text-xs">{row.models.join(", ")}</span>
      ) : (
        <span className="text-muted-foreground">–</span>
      ),
  },
  {
    id: "spans",
    header: t("columns.spans"),
    width: "w-20",
    cell: (row) => <span className="font-mono text-xs">{row.span_count}</span>,
  },
  {
    id: "duration",
    header: t("columns.duration"),
    width: "w-24",
    cell: (row) => (
      <span className="font-mono text-xs">
        {formatDurationMs(row.total_duration_ms)}
      </span>
    ),
  },
  {
    id: "status",
    header: t("columns.status"),
    width: "w-24",
    cell: (row) => (
      <StatusBadge tone={row.has_errors ? "error" : "ok"}>
        {row.has_errors ? t("status.error") : t("status.ok")}
      </StatusBadge>
    ),
  },
];

function TraceInspectorPane({
  traceId,
  detail,
  loading,
  error,
  sessionId,
  sessionEvidence,
  sessionEvidenceLoading,
  sessionEvidenceError,
  onClose,
}: {
  traceId: string | null;
  detail: TraceDetail | null;
  loading?: boolean;
  error?: string;
  sessionId: string | null;
  sessionEvidence?: SessionEvidence | null;
  sessionEvidenceLoading?: boolean;
  sessionEvidenceError?: string;
  onClose: () => void;
}) {
  const t = useTranslations("activity.traces");
  const [activeSpanId, setActiveSpanId] = React.useState<string | null>(null);
  const [tab, setTab] = React.useState<"waterfall" | "evidence">(
    traceId ? "waterfall" : "evidence",
  );

  const tree = React.useMemo(
    () => (detail ? buildSpanTree(detail.spans) : []),
    [detail],
  );

  const activeSpan = React.useMemo(() => {
    if (!detail || detail.spans.length === 0) return null;
    if (activeSpanId) {
      const match = detail.spans.find((s) => s.span_id === activeSpanId);
      if (match) return match;
    }
    return (
      detail.spans.find(
        (s) => Object.keys(s.telemetry_attributes ?? {}).length > 0,
      ) ?? detail.spans[0]
    );
  }, [detail, activeSpanId]);

  const totalMs = Math.max(detail?.total_duration_ms ?? 0, 1);
  const effectiveSessionId = detail?.session_id || sessionId || null;

  return (
    <aside
      aria-label={t("inspector.tabsLabel")}
      className="flex min-w-0 flex-col rounded-lg border bg-card"
    >
      <div className="flex items-start justify-between gap-3 border-b px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold break-words">
            {tab === "evidence" && !traceId
              ? t("evidence.title")
              : t("drawer.title")}
          </h2>
          <p className="text-xs text-muted-foreground">
            {detail
              ? t("drawer.description", {
                  count: detail.span_count,
                  duration: formatDurationMs(detail.total_duration_ms),
                })
              : (traceId ?? effectiveSessionId ?? "")}
          </p>
        </div>
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          aria-label={t("drawer.close")}
          onClick={onClose}
        >
          <XIcon className="size-4" aria-hidden />
        </Button>
      </div>

      <div className="flex flex-col gap-4 overflow-y-auto p-4">
        <Tabs
          value={tab}
          onValueChange={(value) => setTab(value as "waterfall" | "evidence")}
        >
          <TabsList aria-label={t("inspector.tabsLabel")}>
            {traceId && (
              <TabsTrigger value="waterfall">
                {t("inspector.waterfallTab")}
              </TabsTrigger>
            )}
            <TabsTrigger value="evidence">
              {t("inspector.evidenceTab")}
            </TabsTrigger>
          </TabsList>

          {traceId && (
            <TabsContent value="waterfall" className="mt-4 flex flex-col gap-4">
              {loading && (
                <p className="text-sm text-muted-foreground">
                  {t("drawer.loading")}
                </p>
              )}
              {!loading && error && (
                <p className="text-sm text-destructive" role="alert">
                  {error}
                </p>
              )}
              {!loading && !error && detail && (
                <>
                  <DefinitionList
                    columns={2}
                    items={[
                      {
                        term: t("drawer.traceId"),
                        description: (
                          <span className="break-all font-mono text-xs">
                            {detail.trace_id}
                          </span>
                        ),
                      },
                      {
                        term: t("drawer.agentId"),
                        description: (
                          <span className="font-mono text-xs">
                            {detail.agent_id || "–"}
                          </span>
                        ),
                      },
                      {
                        term: t("drawer.sessionId"),
                        description: detail.session_id ? (
                          <span className="break-all font-mono text-xs">
                            {detail.session_id}
                          </span>
                        ) : null,
                      },
                      {
                        term: t("drawer.totalDuration"),
                        description: (
                          <span className="font-mono text-xs">
                            {formatDurationMs(detail.total_duration_ms)}
                          </span>
                        ),
                      },
                    ]}
                  />

                  <section aria-label={t("drawer.waterfallHeading")}>
                    <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      {t("drawer.waterfallHeading")}
                    </h3>
                    <div className="flex flex-col divide-y rounded-md border">
                      {tree.map(({ span, depth }) => {
                        const kind = spanStatusKind(span.status);
                        const leftPct = Math.min(
                          98,
                          Math.max(0, (span.offset_ms / totalMs) * 100),
                        );
                        const widthPct = Math.min(
                          100 - leftPct,
                          Math.max(2, (span.duration_ms / totalMs) * 100),
                        );
                        const isSelected = span.span_id === activeSpan?.span_id;
                        const pills = highlightAttributes(
                          span.telemetry_attributes ?? {},
                        ).slice(0, 3);

                        return (
                          <button
                            key={
                              span.span_id ||
                              `${span.span_name}-${span.offset_ms}`
                            }
                            type="button"
                            onClick={() => setActiveSpanId(span.span_id)}
                            className={`flex flex-col gap-1.5 px-3 py-2 text-left transition-colors hover:bg-muted/50 ${
                              isSelected ? "bg-muted/70" : ""
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div
                                className="flex min-w-0 items-center gap-2"
                                style={{ paddingLeft: `${depth * 16}px` }}
                              >
                                {depth > 0 && (
                                  <span
                                    className="text-xs text-muted-foreground"
                                    aria-hidden
                                  >
                                    ↳
                                  </span>
                                )}
                                <span className="truncate font-mono text-xs font-medium">
                                  {span.span_name}
                                </span>
                                <StatusBadge
                                  tone={
                                    kind === "error"
                                      ? "error"
                                      : kind === "ok"
                                        ? "ok"
                                        : "muted"
                                  }
                                >
                                  {t(`status.${kind}`)}
                                </StatusBadge>
                              </div>
                              <span className="shrink-0 font-mono text-xs text-muted-foreground">
                                {formatDurationMs(span.duration_ms)}
                              </span>
                            </div>

                            <div className="relative h-2 w-full overflow-hidden rounded-full bg-muted">
                              <div
                                className={`absolute top-0 h-full rounded-full ${
                                  kind === "error"
                                    ? "bg-destructive"
                                    : "bg-primary"
                                }`}
                                style={{
                                  left: `${leftPct}%`,
                                  width: `${widthPct}%`,
                                }}
                              />
                            </div>

                            <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-muted-foreground">
                              <span className="font-mono">
                                {t("drawer.offset", {
                                  ms: formatDurationMs(span.offset_ms),
                                })}
                              </span>
                              {pills.length > 0 && (
                                <div className="flex flex-wrap gap-1">
                                  {pills.map(([k, v]) => (
                                    <span
                                      key={k}
                                      className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px] ring-1 ring-border"
                                    >
                                      {k}={v}
                                    </span>
                                  ))}
                                </div>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </section>

                  {activeSpan && (
                    <section aria-label={t("drawer.attributesHeading")}>
                      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                        {t("drawer.attributesHeading")} ·{" "}
                        <span className="font-mono normal-case text-foreground">
                          {activeSpan.span_name}
                        </span>
                      </h3>
                      {Object.keys(activeSpan.telemetry_attributes ?? {})
                        .length === 0 ? (
                        <p className="text-xs text-muted-foreground">
                          {t("drawer.noAttributes")}
                        </p>
                      ) : (
                        <div className="rounded-md border bg-muted/30 p-3">
                          <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            {Object.entries(
                              activeSpan.telemetry_attributes,
                            ).map(([key, value]) => (
                              <div
                                key={key}
                                className="flex flex-col gap-0.5 break-all"
                              >
                                <dt className="font-mono text-[11px] text-muted-foreground">
                                  {key}
                                </dt>
                                <dd className="font-mono text-xs text-foreground">
                                  {typeof value === "object"
                                    ? JSON.stringify(value)
                                    : String(value)}
                                </dd>
                              </div>
                            ))}
                          </dl>
                        </div>
                      )}
                    </section>
                  )}
                </>
              )}
            </TabsContent>
          )}

          <TabsContent value="evidence" className="mt-4">
            <SessionEvidenceInspector
              sessionId={effectiveSessionId}
              evidence={sessionEvidence ?? null}
              loading={sessionEvidenceLoading}
              error={sessionEvidenceError}
            />
          </TabsContent>
        </Tabs>
      </div>
    </aside>
  );
}

/**
 * Activity > Traces: tenant-scoped OTLP trace list with a responsive
 * split-pane inspector combining the span waterfall and inline #500
 * Retained Session Evidence.
 */
export function TracesScreen({
  traces,
  filters,
  onFiltersChange,
  onRefresh,
  selectedTraceId,
  selectedTrace,
  detailLoading,
  detailError,
  onSelectTrace,
  sessions = [],
  selectedSessionId = null,
  sessionEvidence = null,
  sessionEvidenceLoading = false,
  sessionEvidenceError = "",
  onSelectSession,
}: TracesScreenProps) {
  const t = useTranslations("activity.traces");
  const isFiltered = Boolean(
    filters.agentId.trim() ||
    filters.sessionId.trim() ||
    filters.windowHours !== DEFAULT_TRACE_FILTERS.windowHours,
  );

  const controller = useListController({
    ...traces,
    isFiltered,
    clearFilters: () => onFiltersChange(DEFAULT_TRACE_FILTERS),
    pageSize: 50,
  });

  const windowOptions = React.useMemo(
    () => [
      { value: "1", label: t("filters.windowOptions.1") },
      { value: "6", label: t("filters.windowOptions.6") },
      { value: "24", label: t("filters.windowOptions.24") },
      { value: "168", label: t("filters.windowOptions.168") },
      { value: "720", label: t("filters.windowOptions.720") },
    ],
    [t],
  );

  const inspectorOpen = selectedTraceId !== null || selectedSessionId !== null;

  return (
    <PageFrame
      crumbs={[activityCrumb("traces")]}
      title={t("title")}
      description={t("description")}
      primaryAction={
        <Button size="sm" variant="outline" onClick={onRefresh}>
          <RefreshCwIcon aria-hidden />
          {t("refresh")}
        </Button>
      }
    >
      {sessions.length > 0 && onSelectSession && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/20 px-3 py-2">
          <span className="text-xs font-medium text-muted-foreground">
            {t("inspector.recentSessions")}:
          </span>
          {sessions.slice(0, 6).map((session) => {
            const active = selectedSessionId === session.session_id;
            return (
              <Button
                key={session.session_id}
                type="button"
                size="sm"
                variant={active ? "default" : "outline"}
                onClick={() => onSelectSession(session.session_id)}
              >
                <span className="font-mono text-xs">{session.session_id}</span>
                <span className="text-[11px] opacity-80">
                  ({session.harness})
                </span>
              </Button>
            );
          })}
        </div>
      )}

      <div
        className={
          inspectorOpen
            ? "grid grid-cols-1 items-start gap-4 lg:grid-cols-12"
            : "min-w-0"
        }
      >
        <div className={inspectorOpen ? "min-w-0 lg:col-span-6" : "min-w-0"}>
          <DataTable
            label={t("tableLabel")}
            controller={controller}
            columns={columns(t)}
            getRowId={(row) => row.trace_id}
            onRowActivate={(row) => onSelectTrace(row.trace_id)}
            rowLabel={(row) =>
              t("rowLabel", {
                name: row.root_span_name,
                agent: row.agent_id || "unknown",
                time: formatDateTime(row.started_at),
              })
            }
            empty={{
              icon: <GitBranchIcon className="size-5" aria-hidden />,
              title: t("empty.title"),
              description: t("empty.description"),
              actionHref: "/agents",
              actionLabel: t("empty.action"),
            }}
            emptyFiltered={{
              title: t("emptyFiltered.title"),
              description: t("emptyFiltered.description"),
            }}
            toolbar={
              <>
                <FilterSelect
                  label={t("filters.window")}
                  value={String(filters.windowHours)}
                  options={windowOptions}
                  onChange={(value) =>
                    onFiltersChange({
                      ...filters,
                      windowHours: Number(value) || 24,
                    })
                  }
                />
                <input
                  type="search"
                  aria-label={t("filters.agentLabel")}
                  placeholder={t("filters.agentPlaceholder")}
                  value={filters.agentId}
                  onChange={(e) =>
                    onFiltersChange({ ...filters, agentId: e.target.value })
                  }
                  className="h-8 rounded-md border bg-background px-2.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                <input
                  type="search"
                  aria-label={t("filters.sessionLabel")}
                  placeholder={t("filters.sessionPlaceholder")}
                  value={filters.sessionId}
                  onChange={(e) =>
                    onFiltersChange({ ...filters, sessionId: e.target.value })
                  }
                  className="h-8 rounded-md border bg-background px-2.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
              </>
            }
          />
        </div>

        {inspectorOpen && (
          <div className="min-w-0 lg:col-span-6">
            <TraceInspectorPane
              key={`${selectedTraceId ?? ""}:${selectedSessionId ?? ""}`}
              traceId={selectedTraceId}
              detail={selectedTrace}
              loading={detailLoading}
              error={detailError}
              sessionId={selectedSessionId}
              sessionEvidence={sessionEvidence}
              sessionEvidenceLoading={sessionEvidenceLoading}
              sessionEvidenceError={sessionEvidenceError}
              onClose={() => {
                onSelectTrace(null);
                onSelectSession?.(null);
              }}
            />
          </div>
        )}
      </div>
    </PageFrame>
  );
}
