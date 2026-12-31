import {
  Button,
  ConfirmDialog,
  DefinitionList,
  EmptyState,
  ErrorState,
  Field,
  Input,
  LoadingState,
  Panel,
  Section,
  StatusBadge,
  Textarea,
} from "@calliopelabs/ui";
import {
  ActivityIcon,
  LockIcon,
  PlusIcon,
  ShieldAlertIcon,
  XIcon,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import {
  checkRunawayLoop,
  type LoopCheckRequest,
  type LoopCheckResult,
  type LoopToolCall,
} from "@/lib/loop-check";

import { SEVERITY_TONE, formatTime, toneOf, words } from "./format";

/** GET /agents/{agent_id}/control (backend/zentinelle/api/views/agent_control.py), as the tab reads it. */
export interface AgentControlData {
  agent: {
    agent_id?: string;
    status?: string;
    health?: string;
    tools?: unknown[];
    model_routes?: unknown[];
    data_access?: unknown[];
    authority?: unknown[];
    budget?: Record<string, unknown>;
    containment?: { denied_tools?: string[] };
  };
  policies: {
    id: string;
    name: string;
    type: string;
    version: number;
    enforcement: string;
  }[];
  incidents?: { id: string; status: string; severity: string; title: string }[];
  decision_traces?: {
    trace_id: string;
    action: string;
    timestamp: string | null;
  }[];
}

export type KillSwitchAction = "suspend" | "revoke" | "emergency_stop";
export type ControlAction = KillSwitchAction | "contain_tools";

export interface ControlActionPayload {
  denied_tools?: string[];
}

export interface AgentControlsTabProps {
  agentName: string;
  /** `denied` is the 401 or 403 the endpoint answers anyone but an administrator. */
  state: "loading" | "ready" | "denied" | "error";
  data: AgentControlData | null;
  error?: { message: string } | null;
  onRetry?: () => void;
  /**
   * POST /agents/{agent_id}/control. Reject with the server's message (an
   * organization that requires approval for control actions answers 403).
   */
  onAction: (
    action: ControlAction,
    payload?: ControlActionPayload,
  ) => Promise<void>;
  /** POST /observability/loop-check. Defaults to REST client. */
  onLoopCheck?: (request: LoopCheckRequest) => Promise<LoopCheckResult>;
}

/** The stop/kill-switch actions, named under `agents.controls.actions`; destructive ones are red. */
const KILL_SWITCH_ACTIONS: Record<KillSwitchAction, { destructive: boolean }> =
  {
    suspend: { destructive: false },
    revoke: { destructive: true },
    emergency_stop: { destructive: true },
  };

function show(value: unknown) {
  return typeof value === "string" ? value : JSON.stringify(value);
}

function normalizeTools(values: unknown[] | undefined): string[] {
  if (!values?.length) return [];
  return Array.from(
    new Set(
      values
        .map((v) => (typeof v === "string" ? v.trim() : show(v).trim()))
        .filter(Boolean),
    ),
  );
}

function sameList(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  const sa = [...a].sort();
  const sb = [...b].sort();
  return sa.every((v, i) => v === sb[i]);
}

function statusTone(
  status: string | undefined,
): "ok" | "warn" | "error" | "muted" {
  const lower = (status ?? "").toLowerCase();
  if (lower === "active" || lower === "online") return "ok";
  if (lower === "suspended" || lower === "quarantined") return "warn";
  if (lower === "terminated" || lower === "revoked") return "error";
  return "muted";
}

function Values({
  values,
  none,
}: {
  values: unknown[] | undefined;
  none: string;
}) {
  if (!values?.length)
    return <p className="text-muted-foreground text-sm">{none}</p>;
  return (
    <ul className="flex flex-wrap gap-1">
      {values.map((value, i) => (
        <li
          key={`${show(value)}-${i}`}
          className="bg-muted rounded-lg px-2 py-0.5 font-mono text-xs [overflow-wrap:anywhere]"
        >
          {show(value)}
        </li>
      ))}
    </ul>
  );
}

function buildSampleLoopCalls(tools: readonly string[]): LoopToolCall[] {
  const primary = tools[0] || "search_kb";
  const now = Date.now();
  return Array.from({ length: 5 }, (_, idx) => ({
    tool: primary,
    args: { query: "status check" },
    status: idx >= 2 ? "error" : "ok",
    timestamp: new Date(now - (5 - idx) * 4000).toISOString(),
  }));
}

/**
 * Controls (admin): the authority the agent registered (tools, model
 * routes, data access, budget), interactive tool containment (`contain_tools`),
 * kill-switch actions (QUARANTINE / REVOKE_KEY / STOP), and runaway loop check.
 */
export function AgentControlsTab({
  agentName,
  state,
  data,
  error,
  onRetry,
  onAction,
  onLoopCheck = checkRunawayLoop,
}: AgentControlsTabProps) {
  const t = useTranslations("agents.controls");
  const [pending, setPending] = React.useState<KillSwitchAction | null>(null);

  const savedDenied = React.useMemo(
    () => normalizeTools(data?.agent.containment?.denied_tools),
    [data?.agent.containment?.denied_tools],
  );
  const registeredTools = React.useMemo(
    () => normalizeTools(data?.agent.tools),
    [data?.agent.tools],
  );

  const [draftDenied, setDraftDenied] = React.useState<string[] | null>(null);
  const deniedTools = draftDenied ?? savedDenied;
  const [customToolInput, setCustomToolInput] = React.useState("");
  const [applyingContainment, setApplyingContainment] = React.useState(false);
  const [containmentError, setContainmentError] = React.useState<string | null>(
    null,
  );
  const [containmentSaved, setContainmentSaved] = React.useState(false);

  const [loopInput, setLoopInput] = React.useState(() =>
    JSON.stringify(buildSampleLoopCalls(registeredTools), null, 2),
  );
  const [loopInputError, setLoopInputError] = React.useState<string | null>(
    null,
  );
  const [loopRunning, setLoopRunning] = React.useState(false);
  const [loopResult, setLoopResult] = React.useState<LoopCheckResult | null>(
    null,
  );
  const [loopError, setLoopError] = React.useState<string | null>(null);

  if (state === "loading")
    return <LoadingState label={t("loading")} variant="page" />;
  if (state === "denied")
    return (
      <EmptyState
        icon={<LockIcon />}
        title={t("denied.title")}
        description={t("denied.description")}
      />
    );
  if (state === "error" || !data)
    return <ErrorState title={t("error")} error={error} onRetry={onRetry} />;

  const agent = data.agent;
  const budget =
    agent.budget && Object.keys(agent.budget).length ? agent.budget : null;
  const none = t("noneRegistered");
  const containmentDirty = !sameList(deniedTools, savedDenied);

  const toggleDeniedTool = (tool: string) => {
    setContainmentSaved(false);
    setContainmentError(null);
    setDraftDenied((prev) => {
      const current = prev ?? savedDenied;
      return current.includes(tool)
        ? current.filter((item) => item !== tool)
        : [...current, tool].sort();
    });
  };

  const addCustomTools = () => {
    const parsed = customToolInput
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (!parsed.length) return;
    setContainmentSaved(false);
    setContainmentError(null);
    setDraftDenied((prev) =>
      Array.from(new Set([...(prev ?? savedDenied), ...parsed])).sort(),
    );
    setCustomToolInput("");
  };

  const applyContainment = async (toolsToDeny: string[] = deniedTools) => {
    setApplyingContainment(true);
    setContainmentError(null);
    setContainmentSaved(false);
    try {
      await onAction("contain_tools", {
        denied_tools: [...toolsToDeny].sort(),
      });
      setDraftDenied([...toolsToDeny].sort());
      setContainmentSaved(true);
    } catch (failure) {
      setContainmentError(
        failure instanceof Error ? failure.message : String(failure),
      );
    } finally {
      setApplyingContainment(false);
    }
  };

  const runLoopCheck = async () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(loopInput || "[]");
    } catch {
      setLoopInputError(t("loopCheck.invalidJson"));
      return;
    }
    if (
      !Array.isArray(parsed) ||
      parsed.some((item) => !item || typeof item !== "object")
    ) {
      setLoopInputError(t("loopCheck.invalidJson"));
      return;
    }
    setLoopInputError(null);
    setLoopError(null);
    setLoopRunning(true);
    try {
      const result = await onLoopCheck({
        tool_calls: parsed as LoopToolCall[],
      });
      setLoopResult(result);
    } catch (failure) {
      setLoopError(
        failure instanceof Error ? failure.message : String(failure),
      );
    } finally {
      setLoopRunning(false);
    }
  };

  const offendingTools = loopResult
    ? Array.from(
        new Set(
          loopResult.signals.flatMap((sig) => [
            ...(sig.tool ? [sig.tool] : []),
            ...(sig.tools ?? []),
          ]),
        ),
      )
    : [];

  return (
    <>
      <Section
        title={t("authority.title")}
        description={t("authority.description")}
        action={
          <div className="flex flex-wrap items-center gap-2">
            {agent.status && (
              <StatusBadge tone={statusTone(agent.status)}>
                {words(agent.status)}
              </StatusBadge>
            )}
            {(Object.keys(KILL_SWITCH_ACTIONS) as KillSwitchAction[]).map(
              (key) => (
                <Button
                  key={key}
                  size="sm"
                  variant={
                    KILL_SWITCH_ACTIONS[key].destructive
                      ? "destructive"
                      : "outline"
                  }
                  onClick={() => setPending(key)}
                  title={t(`actions.${key}.code`)}
                >
                  {t(`actions.${key}.label`)}
                </Button>
              ),
            )}
          </div>
        }
      >
        <div className="grid gap-4 md:grid-cols-2">
          <Panel title={t("cards.tools")}>
            <Values values={agent.tools} none={none} />
          </Panel>
          <Panel title={t("cards.modelRoutes")}>
            <Values values={agent.model_routes} none={none} />
          </Panel>
          <Panel title={t("cards.dataAccess")}>
            <Values values={agent.data_access} none={none} />
          </Panel>
          <Panel title={t("cards.authorityTags")}>
            <Values values={agent.authority} none={none} />
          </Panel>
          <Panel title={t("cards.contained")}>
            <Values
              values={agent.containment?.denied_tools}
              none={t("nothingContained")}
            />
          </Panel>
          <Panel title={t("cards.budget")}>
            {budget ? (
              <DefinitionList
                items={Object.entries(budget)
                  .filter(([, value]) => value != null && value !== "")
                  .map(([term, value]) => ({
                    term: words(term),
                    description: (
                      <span className="font-mono text-xs">{show(value)}</span>
                    ),
                  }))}
              />
            ) : (
              <p className="text-muted-foreground text-sm">{t("noBudget")}</p>
            )}
          </Panel>
        </div>
      </Section>

      <Section
        title={t("containment.title")}
        description={t("containment.description")}
      >
        <Panel>
          <div className="flex flex-col gap-4">
            {registeredTools.length > 0 && (
              <div className="flex flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">
                  {t("containment.allowedLabel")} /{" "}
                  {t("containment.deniedLabel")}
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {registeredTools.map((tool) => {
                    const denied = deniedTools.includes(tool);
                    return (
                      <Button
                        key={tool}
                        type="button"
                        size="sm"
                        variant={denied ? "destructive" : "outline"}
                        aria-pressed={denied}
                        aria-label={t("containment.toggleTool", { tool })}
                        onClick={() => toggleDeniedTool(tool)}
                      >
                        <span className="font-mono text-xs">{tool}</span>
                        <span className="text-[10px] opacity-80">
                          {denied ? "DENY" : "ALLOW"}
                        </span>
                      </Button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-end gap-2">
              <Field
                label={t("containment.customLabel")}
                className="min-w-60 flex-1"
              >
                <Input
                  placeholder={t("containment.customPlaceholder")}
                  value={customToolInput}
                  onChange={(e) => setCustomToolInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addCustomTools();
                    }
                  }}
                />
              </Field>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={addCustomTools}
              >
                <PlusIcon className="size-3.5" aria-hidden />
                {t("containment.addButton")}
              </Button>
            </div>

            {deniedTools.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {deniedTools.map((tool) => (
                  <span
                    key={tool}
                    className="inline-flex items-center gap-1 rounded-md border border-destructive/30 bg-destructive/10 px-2 py-0.5 font-mono text-xs text-destructive"
                  >
                    {tool}
                    <button
                      type="button"
                      aria-label={`Remove ${tool}`}
                      onClick={() => toggleDeniedTool(tool)}
                      className="rounded hover:bg-destructive/20"
                    >
                      <XIcon className="size-3" aria-hidden />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {containmentError && (
              <p className="text-sm text-destructive" role="alert">
                {containmentError}
              </p>
            )}
            {containmentSaved && (
              <p className="text-sm text-muted-foreground" role="status">
                {t("containment.savedNote")}
              </p>
            )}

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                disabled={applyingContainment || !containmentDirty}
                onClick={() => void applyContainment(deniedTools)}
              >
                <ShieldAlertIcon className="size-3.5" aria-hidden />
                {applyingContainment
                  ? t("containment.applying")
                  : t("containment.applyButton")}
              </Button>
              {deniedTools.length > 0 && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={applyingContainment}
                  onClick={() => {
                    setDraftDenied([]);
                    setContainmentSaved(false);
                  }}
                >
                  {t("containment.clearButton")}
                </Button>
              )}
              {!containmentDirty && (
                <span className="text-xs text-muted-foreground">
                  {t("containment.noChanges")}
                </span>
              )}
            </div>
          </div>
        </Panel>
      </Section>

      <Section
        title={t("loopCheck.title")}
        description={t("loopCheck.description")}
      >
        <Panel>
          <div className="flex flex-col gap-4">
            <Field
              label={t("loopCheck.inputLabel")}
              error={loopInputError ?? undefined}
            >
              <Textarea
                rows={5}
                className="min-h-24 py-2 font-mono text-xs"
                value={loopInput}
                onChange={(e) => setLoopInput(e.target.value)}
              />
            </Field>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                disabled={loopRunning}
                onClick={() => void runLoopCheck()}
              >
                <ActivityIcon className="size-3.5" aria-hidden />
                {loopRunning
                  ? t("loopCheck.running")
                  : t("loopCheck.runButton")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setLoopInput(
                    JSON.stringify(
                      buildSampleLoopCalls(registeredTools),
                      null,
                      2,
                    ),
                  );
                  setLoopInputError(null);
                }}
              >
                {t("loopCheck.loadSample")}
              </Button>
            </div>

            {loopError && (
              <p className="text-sm text-destructive" role="alert">
                {loopError}
              </p>
            )}

            {loopResult && (
              <div
                className="flex flex-col gap-3 rounded-md border bg-muted/20 p-3"
                aria-live="polite"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={loopResult.is_loop ? "error" : "ok"}>
                      {loopResult.is_loop
                        ? t("loopCheck.loopDetected")
                        : t("loopCheck.noLoop")}
                    </StatusBadge>
                    <span className="text-xs text-muted-foreground">
                      {t("loopCheck.recommendedAction")}:{" "}
                      <strong className="font-mono text-foreground">
                        {loopResult.recommended_action}
                      </strong>
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {t("loopCheck.totalCalls")}:{" "}
                      <strong className="font-mono text-foreground">
                        {loopResult.total_calls}
                      </strong>
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {loopResult.recommended_action === "contain" &&
                      offendingTools.length > 0 && (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={applyingContainment}
                          onClick={() =>
                            void applyContainment(
                              Array.from(
                                new Set([...deniedTools, ...offendingTools]),
                              ),
                            )
                          }
                        >
                          {t("loopCheck.escalateContain")}
                        </Button>
                      )}
                    {loopResult.recommended_action === "stop" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="destructive"
                        onClick={() => setPending("emergency_stop")}
                      >
                        {t("loopCheck.escalateStop")}
                      </Button>
                    )}
                  </div>
                </div>

                {loopResult.signals.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    {t("loopCheck.noSignals")}
                  </p>
                ) : (
                  <ul className="flex flex-col divide-y rounded-md border bg-background">
                    {loopResult.signals.map((sig, idx) => (
                      <li
                        key={`${sig.type}-${idx}`}
                        className="flex flex-col gap-0.5 px-3 py-2 text-xs"
                      >
                        <div className="flex items-center gap-2">
                          <StatusBadge tone="warn">{sig.type}</StatusBadge>
                          {sig.tool && (
                            <span className="font-mono font-medium">
                              {sig.tool}
                            </span>
                          )}
                        </div>
                        <span className="text-muted-foreground">
                          {sig.detail}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </Panel>
      </Section>

      <Section title={t("incidents.title")}>
        {data.incidents?.length ? (
          <ul className="divide-y rounded-lg border">
            {data.incidents.map((incident) => (
              <li
                key={incident.id}
                className="flex items-center justify-between gap-3 px-3 py-2"
              >
                <span className="min-w-0 text-sm [overflow-wrap:anywhere]">
                  {incident.title}
                </span>
                <span className="flex shrink-0 gap-2">
                  <StatusBadge tone={toneOf(SEVERITY_TONE, incident.severity)}>
                    {incident.severity}
                  </StatusBadge>
                  <StatusBadge tone="muted">
                    {words(incident.status)}
                  </StatusBadge>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground text-sm">
            {t("incidents.empty")}
          </p>
        )}
      </Section>
      <Section title={t("traces.title")} description={t("traces.description")}>
        {data.decision_traces?.length ? (
          <ul className="divide-y rounded-lg border">
            {data.decision_traces.map((trace) => (
              <li
                key={`${trace.trace_id}-${trace.timestamp}`}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <span className="font-mono text-xs [overflow-wrap:anywhere]">
                  {trace.trace_id}
                </span>
                <span className="text-muted-foreground">
                  {t("traces.row", {
                    action: words(trace.action),
                    time: formatTime(trace.timestamp),
                  })}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground text-sm">{t("traces.empty")}</p>
        )}
      </Section>
      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => !open && setPending(null)}
        title={
          pending ? t(`actions.${pending}.title`, { name: agentName }) : ""
        }
        description={pending ? t(`actions.${pending}.description`) : undefined}
        confirmLabel={pending ? t(`actions.${pending}.label`) : undefined}
        destructive={
          pending ? KILL_SWITCH_ACTIONS[pending].destructive : undefined
        }
        onConfirm={async () => {
          if (pending) await onAction(pending);
        }}
      />
    </>
  );
}
