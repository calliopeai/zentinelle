import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "/api/zentinelle/v1";

export interface TraceSummary {
  trace_id: string;
  session_id: string;
  agent_id: string;
  root_span_name: string;
  span_count: number;
  total_duration_ms: number;
  has_errors: boolean;
  started_at: string;
  models: string[];
}

export interface TraceSpan {
  span_id: string;
  parent_span_id: string;
  span_name: string;
  span_kind: number | string;
  duration_ms: number;
  status: number | string;
  occurred_at: string;
  offset_ms: number;
  telemetry_attributes: Record<string, unknown>;
}

export interface TraceDetail {
  trace_id: string;
  session_id: string;
  agent_id: string;
  total_duration_ms: number;
  span_count: number;
  spans: TraceSpan[];
}

export interface TraceListParams {
  windowHours?: number;
  agentId?: string;
  sessionId?: string;
  limit?: number;
}

export async function listTraces(
  params: TraceListParams = {},
  signal?: AbortSignal,
): Promise<TraceSummary[]> {
  const query = new URLSearchParams();
  if (params.windowHours != null) {
    query.set("window_hours", String(params.windowHours));
  }
  if (params.agentId?.trim()) {
    query.set("agent_id", params.agentId.trim());
  }
  if (params.sessionId?.trim()) {
    query.set("session_id", params.sessionId.trim());
  }
  if (params.limit != null) {
    query.set("limit", String(params.limit));
  }
  const qs = query.toString();
  const response = await authenticatedFetch(
    `${API_URL}/traces${qs ? `?${qs}` : ""}`,
    { cache: "no-store", signal },
  );
  if (!response.ok) {
    throw new Error(
      response.status === 401 || response.status === 403
        ? "Your session cannot view traces. Sign in with an authorized account."
        : "Traces could not be loaded.",
    );
  }
  const data = await response.json();
  if (!Array.isArray(data.traces)) {
    throw new Error("The traces response was invalid.");
  }
  return data.traces as TraceSummary[];
}

export async function getTraceDetail(
  traceId: string,
  signal?: AbortSignal,
): Promise<TraceDetail> {
  const response = await authenticatedFetch(
    `${API_URL}/traces/${encodeURIComponent(traceId)}`,
    { cache: "no-store", signal },
  );
  if (!response.ok) {
    throw new Error(
      response.status === 404
        ? "This trace could not be found."
        : "Trace spans could not be loaded.",
    );
  }
  const data = await response.json();
  if (!data || !Array.isArray(data.spans)) {
    throw new Error("The trace detail response was invalid.");
  }
  return data as TraceDetail;
}
