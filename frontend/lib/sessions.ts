import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

export interface SessionPolicyDecisions {
  allowed: number;
  denied: number;
  ask: number;
}

export interface SessionSummary {
  session_id: string;
  harness: string;
  agent_ids: string[];
  trace_count: number;
  event_count: number;
  models_used: string[];
  policy_decisions: SessionPolicyDecisions;
  outcome: string | null;
  started_at: string | null;
  ended_at: string | null;
}

export type SessionTimelineKind =
  | "span"
  | "tool_call"
  | "policy_decision"
  | "approval_hold"
  | "task_outcome"
  | "event";

export interface SessionTimelineEntry {
  occurred_at: string;
  kind: SessionTimelineKind;
  event_type: string;
  event_id?: string;
  agent_id?: string;
  trace_id?: string;
  span_id?: string;
  parent_span_id?: string;
  span_name?: string;
  openinference_span_kind?: string;
  model?: string;
  tool_name?: string;
  decision?: string;
  reason?: string;
  approval_request_id?: string;
  duration_ms?: number;
  status?: number | string;
  assertions_passed?: boolean;
}

export interface SessionEvidence {
  schema: string;
  tenant_id: string;
  session_id: string;
  harness: string;
  trace_ids: string[];
  agent_ids: string[];
  models_used: string[];
  tools_invoked: string[];
  policy_decisions: SessionPolicyDecisions;
  total_tokens: number;
  total_cost_usd: number;
  outcome: string | null;
  started_at: string | null;
  ended_at: string | null;
  event_count: number;
  usage_count: number;
  timeline: SessionTimelineEntry[];
  evidence_digest: string;
}

export interface SessionListParams {
  windowDays?: number;
  limit?: number;
}

export function sessionEvidenceDownloadUrl(sessionId: string): string {
  return `${API_URL}/sessions/${encodeURIComponent(sessionId)}/evidence?download=1`;
}

export async function listSessions(
  params: SessionListParams = {},
  signal?: AbortSignal,
): Promise<SessionSummary[]> {
  const query = new URLSearchParams();
  if (params.windowDays != null) {
    query.set("window_days", String(params.windowDays));
  }
  if (params.limit != null) {
    query.set("limit", String(params.limit));
  }
  const qs = query.toString();
  const response = await authenticatedFetch(
    `${API_URL}/sessions${qs ? `?${qs}` : ""}`,
    { cache: "no-store", signal },
  );
  if (!response.ok) {
    throw new Error(
      response.status === 401 || response.status === 403
        ? "Your session cannot view retained session evidence."
        : "Sessions could not be loaded.",
    );
  }
  const data = (await response.json()) as { sessions?: unknown };
  if (!Array.isArray(data.sessions)) {
    throw new Error("The sessions response was invalid.");
  }
  return data.sessions as SessionSummary[];
}

export async function getSessionEvidence(
  sessionId: string,
  signal?: AbortSignal,
): Promise<SessionEvidence> {
  const response = await authenticatedFetch(
    `${API_URL}/sessions/${encodeURIComponent(sessionId)}/evidence`,
    { cache: "no-store", signal },
  );
  if (!response.ok) {
    throw new Error(
      response.status === 404
        ? `No retained evidence found for session "${sessionId}".`
        : "Session evidence could not be loaded.",
    );
  }
  const data = (await response.json()) as Partial<SessionEvidence>;
  if (
    !data ||
    typeof data.evidence_digest !== "string" ||
    !Array.isArray(data.timeline)
  ) {
    throw new Error("The session evidence response was invalid.");
  }
  return data as SessionEvidence;
}
