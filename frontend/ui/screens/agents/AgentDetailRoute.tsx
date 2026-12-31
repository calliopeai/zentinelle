"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { useEndpoints } from "@/graphql/agents/hooks";
import { useContentViolations } from "@/graphql/content-scanner/hooks";
import { useEvents } from "@/graphql/events/hooks";
import { useInteractionLogs } from "@/graphql/interactions/hooks";
import { useUsageMetrics } from "@/graphql/usage/hooks";
import { authenticatedFetch } from "@/lib/auth/fetch";
import {
  checkRunawayLoop,
  type LoopCheckRequest,
  type LoopCheckResult,
} from "@/lib/loop-check";

import { useListController } from "../../shared/list-controller";
import { AgentActivityTab } from "./AgentActivityTab";
import { AgentComplianceTab } from "./AgentComplianceTab";
import {
  AgentControlsTab,
  type AgentControlData,
  type ControlAction,
  type ControlActionPayload,
} from "./AgentControlsTab";
import { AgentDetailScreen, type AgentTab } from "./AgentDetailScreen";
import {
  AgentEffectivenessScreen,
  type AgentEffectivenessData,
  type EffectivenessPeriod,
  type EffectivenessWindowHours,
} from "./AgentEffectivenessScreen";
import { AgentInteractionsTab } from "./AgentInteractionsTab";
import {
  AgentPoliciesTab,
  type EffectivePolicyRow,
  type ToolPermissions,
} from "./AgentPoliciesTab";
import { AgentUsageTab } from "./AgentUsageTab";
import { toAgentSummary } from "./format";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

/**
 * The two REST reads the agent page makes, injectable so stories and tests
 * answer them. A failure carries the server's message, or none; the panel
 * puts its own in words.
 */
export interface AgentRestClient {
  /** GET /agents/{agent_id}/control. `denied` for 401 and 403. */
  control: (
    agentId: string,
  ) => Promise<{ denied: true } | { denied: false; data: AgentControlData }>;
  /** POST /agents/{agent_id}/control. */
  act: (
    agentId: string,
    action: ControlAction,
    payload?: ControlActionPayload,
  ) => Promise<void>;
  /** POST /observability/loop-check. */
  loopCheck?: (request: LoopCheckRequest) => Promise<LoopCheckResult>;
  /** GET /effective-policy?endpoint={endpoint id}. */
  effective: (
    endpointId: string,
  ) => Promise<{ policies: EffectivePolicyRow[]; tools: ToolPermissions }>;
  /** GET /agent/{agent_id}/effectiveness?window_hours={hours}. */
  effectiveness: (
    agentId: string,
    windowHours: EffectivenessWindowHours,
  ) => Promise<AgentEffectivenessData>;
}

async function messageOf(response: Response) {
  try {
    const body = (await response.json()) as { error?: string; detail?: string };
    return body.error || body.detail || "";
  } catch {
    return "";
  }
}

/** The error, with `fallback` when it says nothing itself. */
function described(error: Error | null, fallback: string) {
  return error && !error.message ? new Error(fallback) : error;
}

export const restClient: AgentRestClient = {
  async control(agentId) {
    const response = await authenticatedFetch(
      `${API_URL}/agents/${encodeURIComponent(agentId)}/control`,
    );
    if (response.status === 401 || response.status === 403)
      return { denied: true };
    if (!response.ok) throw new Error(await messageOf(response));
    return { denied: false, data: (await response.json()) as AgentControlData };
  },
  async act(agentId, action, payload) {
    const response = await authenticatedFetch(
      `${API_URL}/agents/${encodeURIComponent(agentId)}/control`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          ...(payload?.denied_tools
            ? { denied_tools: payload.denied_tools }
            : {}),
        }),
      },
    );
    if (!response.ok) throw new Error(await messageOf(response));
  },
  loopCheck: checkRunawayLoop,
  async effective(endpointId) {
    const response = await authenticatedFetch(
      `${API_URL}/effective-policy?endpoint=${encodeURIComponent(endpointId)}`,
      { headers: { Accept: "application/json" } },
    );
    if (!response.ok) throw new Error(await messageOf(response));
    const body = (await response.json()) as {
      policies: EffectivePolicyRow[];
      resolved: { tool_permissions: ToolPermissions };
    };
    return { policies: body.policies, tools: body.resolved.tool_permissions };
  },
  async effectiveness(agentId, windowHours) {
    const response = await authenticatedFetch(
      `${API_URL}/agent/${encodeURIComponent(agentId)}/effectiveness?window_hours=${windowHours}`,
      { headers: { Accept: "application/json" } },
    );
    if (!response.ok) throw new Error(await messageOf(response));
    return (await response.json()) as AgentEffectivenessData;
  },
};

function useRest<T>(load: () => Promise<T>, key: string) {
  const [result, setResult] = React.useState<{
    key: string;
    value?: T;
    error?: Error;
  } | null>(null);
  const [attempt, setAttempt] = React.useState(0);
  React.useEffect(() => {
    let live = true;
    load().then(
      (value) => live && setResult({ key, value }),
      (error: unknown) =>
        live &&
        setResult({
          key,
          error: error instanceof Error ? error : new Error(String(error)),
        }),
    );
    return () => {
      live = false;
    };
    // `load` is rebuilt every render; `key` names what it loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, attempt]);
  const current = result?.key === key ? result : null;
  return {
    loading: !current,
    value: current?.value,
    error: current?.error ?? null,
    retry: () => {
      setResult(null);
      setAttempt((n) => n + 1);
    },
  };
}

function ActivityPanel({ endpointId }: { endpointId: string }) {
  const { events, loading, error, refetch } = useEvents(
    { endpointId },
    { pollInterval: 10000 },
  );
  const table = useListController({
    rows: events,
    loading,
    error,
    onRetry: () => void refetch(),
  });
  return <AgentActivityTab table={table} />;
}

function InteractionsPanel({ endpointId }: { endpointId: string }) {
  const { interactions, loading, error, refetch } = useInteractionLogs({
    endpointId,
  });
  const table = useListController({
    rows: interactions,
    loading,
    error,
    onRetry: () => void refetch(),
  });
  return <AgentInteractionsTab table={table} />;
}

function UsagePanel({
  endpointId,
  agentId,
}: {
  endpointId: string;
  agentId: string;
}) {
  const tUsage = useTranslations("agents.usage");
  const { data, loading, error, refetch } = useUsageMetrics({ endpointId });
  return (
    <AgentUsageTab
      summary={data?.usageMetrics?.summary ?? null}
      loading={loading}
      error={error}
      onRetry={() => void refetch()}
      window={tUsage("window")}
      usageHref={`/usage?agent=${encodeURIComponent(agentId)}`}
    />
  );
}

function CompliancePanel({
  endpointId,
  agentId,
}: {
  endpointId: string;
  agentId: string;
}) {
  const { violations, loading, error, refetch } = useContentViolations({
    endpointId,
  });
  const table = useListController({
    rows: violations,
    loading,
    error,
    onRetry: () => void refetch(),
  });
  return (
    <AgentComplianceTab
      table={table}
      detectionsHref={`/content-rules/detections?agent=${encodeURIComponent(agentId)}`}
    />
  );
}

function ControlsPanel({
  agentId,
  agentName,
  client,
}: {
  agentId: string;
  agentName: string;
  client: AgentRestClient;
}) {
  const t = useTranslations("agents.detail.errors");
  const control = useRest(() => client.control(agentId), agentId);
  const value = control.value;
  return (
    <AgentControlsTab
      agentName={agentName}
      state={
        control.error
          ? "error"
          : control.loading
            ? "loading"
            : value?.denied
              ? "denied"
              : "ready"
      }
      data={value && !value.denied ? value.data : null}
      error={described(control.error, t("controls"))}
      onRetry={control.retry}
      onAction={async (action, payload) => {
        try {
          await client.act(agentId, action, payload);
        } catch (failure) {
          throw described(
            failure instanceof Error ? failure : new Error(),
            t("action"),
          );
        }
        control.retry();
      }}
      onLoopCheck={client.loopCheck ?? checkRunawayLoop}
    />
  );
}

function PoliciesPanel({
  endpointId,
  agentId,
  client,
}: {
  endpointId: string;
  agentId: string;
  client: AgentRestClient;
}) {
  const t = useTranslations("agents.detail.errors");
  const effective = useRest(() => client.effective(endpointId), endpointId);
  const table = useListController({
    rows: effective.value?.policies ?? [],
    loading: effective.loading,
    error: described(effective.error, t("policies")),
    onRetry: effective.retry,
  });
  return (
    <AgentPoliciesTab
      table={table}
      tools={effective.value?.tools ?? null}
      effectiveHref={`/policies/effective?agent=${encodeURIComponent(agentId)}`}
    />
  );
}

function EffectivenessPanel({
  agentId,
  client,
}: {
  agentId: string;
  client: AgentRestClient;
}) {
  const t = useTranslations("agents.detail.errors");
  const [period, setPeriod] = React.useState<EffectivenessPeriod>("24");
  const windowHours = Number(period) as EffectivenessWindowHours;
  const scorecard = useRest(
    () => client.effectiveness(agentId, windowHours),
    `${agentId}:${windowHours}`,
  );
  return (
    <AgentEffectivenessScreen
      period={period}
      onPeriodChange={setPeriod}
      data={scorecard.value ?? null}
      loading={scorecard.loading}
      error={described(scorecard.error, t("effectiveness"))}
      onRetry={scorecard.retry}
    />
  );
}

export interface AgentDetailRouteProps {
  /** The slug from the path: the Astrolift deeplink's agent_id. */
  agentId: string;
  tab: AgentTab;
  capabilities: readonly string[];
  client?: AgentRestClient;
}

/**
 * An agent's page: the endpoint resolved by its slug (GetEndpoints with
 * `search`, matched exactly, as the deeplink route does today), then only
 * the open tab's query. `app/(app)/agents/[agentId]/{tab}` renders this.
 */
export function AgentDetailRoute({
  agentId,
  tab,
  capabilities,
  client = restClient,
}: AgentDetailRouteProps) {
  const { endpoints, loading, error, refetch } = useEndpoints({
    search: agentId,
  });
  const endpoint = endpoints.find((e) => e.agentId === agentId) ?? null;
  const state = error
    ? "error"
    : loading && !endpoint
      ? "loading"
      : endpoint
        ? "ready"
        : "notFound";
  const isAdmin = capabilities.includes("admin");
  let panel: React.ReactNode = null;
  if (endpoint) {
    const id = endpoint.id;
    panel =
      tab === "activity" ? (
        <ActivityPanel endpointId={id} />
      ) : tab === "interactions" ? (
        <InteractionsPanel endpointId={id} />
      ) : tab === "usage" ? (
        <UsagePanel endpointId={id} agentId={agentId} />
      ) : tab === "effectiveness" ? (
        <EffectivenessPanel agentId={agentId} client={client} />
      ) : tab === "compliance" ? (
        <CompliancePanel endpointId={id} agentId={agentId} />
      ) : tab === "policies" ? (
        <PoliciesPanel endpointId={id} agentId={agentId} client={client} />
      ) : isAdmin ? (
        <ControlsPanel
          agentId={agentId}
          agentName={endpoint.name}
          client={client}
        />
      ) : (
        <AgentControlsTab
          agentName={endpoint.name}
          state="denied"
          data={null}
          onAction={async () => {}}
        />
      );
  }
  return (
    <AgentDetailScreen
      agentId={agentId}
      state={state}
      agent={endpoint ? toAgentSummary(endpoint) : null}
      error={error}
      onRetry={() => void refetch()}
      tab={tab}
      capabilities={capabilities}
    >
      {panel}
    </AgentDetailScreen>
  );
}
