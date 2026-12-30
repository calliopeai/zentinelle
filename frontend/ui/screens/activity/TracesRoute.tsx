"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import {
  getSessionEvidence,
  listSessions,
  type SessionEvidence,
  type SessionListParams,
  type SessionSummary,
} from "@/lib/sessions";
import {
  getTraceDetail,
  listTraces,
  type TraceDetail,
  type TraceListParams,
  type TraceSummary,
} from "@/lib/traces";

import {
  DEFAULT_TRACE_FILTERS,
  TracesScreen,
  type TraceFilters,
} from "./TracesScreen";

export interface TracesClient {
  list: (
    params: TraceListParams,
    signal?: AbortSignal,
  ) => Promise<TraceSummary[]>;
  detail: (traceId: string, signal?: AbortSignal) => Promise<TraceDetail>;
  listSessions?: (
    params?: SessionListParams,
    signal?: AbortSignal,
  ) => Promise<SessionSummary[]>;
  sessionEvidence?: (
    sessionId: string,
    signal?: AbortSignal,
  ) => Promise<SessionEvidence>;
}

const defaultClient: TracesClient = {
  list: listTraces,
  detail: getTraceDetail,
  listSessions,
  sessionEvidence: getSessionEvidence,
};

export interface TracesRouteProps {
  /** REST calls of lib/traces.ts & lib/sessions.ts; stories pass their own. */
  client?: TracesClient;
}

export function TracesRoute({ client = defaultClient }: TracesRouteProps) {
  const t = useTranslations("activity.traces");
  const [filters, setFilters] = React.useState<TraceFilters>(
    DEFAULT_TRACE_FILTERS,
  );
  const [rows, setRows] = React.useState<TraceSummary[]>([]);
  const [sessions, setSessions] = React.useState<SessionSummary[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string>("");

  const [selectedTraceId, setSelectedTraceId] = React.useState<string | null>(
    null,
  );
  const [selectedTrace, setSelectedTrace] = React.useState<TraceDetail | null>(
    null,
  );
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [detailError, setDetailError] = React.useState("");

  const [selectedSessionId, setSelectedSessionId] = React.useState<
    string | null
  >(null);
  const [sessionEvidence, setSessionEvidence] =
    React.useState<SessionEvidence | null>(null);
  const [sessionEvidenceLoading, setSessionEvidenceLoading] =
    React.useState(false);
  const [sessionEvidenceError, setSessionEvidenceError] = React.useState("");

  const listAbort = React.useRef<AbortController | null>(null);
  const detailAbort = React.useRef<AbortController | null>(null);
  const evidenceAbort = React.useRef<AbortController | null>(null);

  const loadSessionEvidence = React.useCallback(
    async (sessionId: string | null) => {
      evidenceAbort.current?.abort();
      setSelectedSessionId(sessionId);
      setSessionEvidence(null);
      setSessionEvidenceError("");
      if (!sessionId || !client.sessionEvidence) {
        setSessionEvidenceLoading(false);
        return;
      }
      const controller = new AbortController();
      evidenceAbort.current = controller;
      setSessionEvidenceLoading(true);
      try {
        const evidence = await client.sessionEvidence(
          sessionId,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setSessionEvidence(evidence);
      } catch (failure) {
        if (controller.signal.aborted) return;
        setSessionEvidenceError(
          failure instanceof Error && failure.message
            ? failure.message
            : t("errors.detail"),
        );
      } finally {
        if (!controller.signal.aborted) setSessionEvidenceLoading(false);
      }
    },
    [client, t],
  );

  const refresh = React.useCallback(async () => {
    listAbort.current?.abort();
    const controller = new AbortController();
    listAbort.current = controller;
    setLoading(true);
    try {
      const [next, nextSessions] = await Promise.all([
        client.list(
          {
            windowHours: filters.windowHours,
            agentId: filters.agentId,
            sessionId: filters.sessionId,
            limit: 50,
          },
          controller.signal,
        ),
        client.listSessions
          ? client
              .listSessions(
                {
                  windowDays: Math.max(
                    1,
                    Math.ceil(filters.windowHours / 24),
                  ),
                  limit: 20,
                },
                controller.signal,
              )
              .catch(() => [] as SessionSummary[])
          : Promise.resolve([] as SessionSummary[]),
      ]);
      if (controller.signal.aborted) return;
      setRows(next);
      setSessions(nextSessions);
      setError("");
    } catch (failure) {
      if (controller.signal.aborted) return;
      setError(
        failure instanceof Error && failure.message
          ? failure.message
          : t("errors.list"),
      );
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [client, filters, t]);

  React.useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => {
      window.clearTimeout(timer);
      listAbort.current?.abort();
    };
  }, [refresh]);

  const selectTrace = React.useCallback(
    async (traceId: string | null) => {
      detailAbort.current?.abort();
      setSelectedTraceId(traceId);
      setSelectedTrace(null);
      setDetailError("");
      if (!traceId) {
        setDetailLoading(false);
        return;
      }
      const controller = new AbortController();
      detailAbort.current = controller;
      setDetailLoading(true);
      try {
        const detail = await client.detail(traceId, controller.signal);
        if (controller.signal.aborted) return;
        setSelectedTrace(detail);
        if (detail.session_id) {
          void loadSessionEvidence(detail.session_id);
        } else {
          void loadSessionEvidence(null);
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        setDetailError(
          failure instanceof Error && failure.message
            ? failure.message
            : t("errors.detail"),
        );
      } finally {
        if (!controller.signal.aborted) setDetailLoading(false);
      }
    },
    [client, loadSessionEvidence, t],
  );

  React.useEffect(() => {
    return () => {
      detailAbort.current?.abort();
      evidenceAbort.current?.abort();
    };
  }, []);

  return (
    <TracesScreen
      traces={{
        rows,
        loading,
        error: error ? { message: error } : undefined,
        onRetry: () => void refresh(),
      }}
      filters={filters}
      onFiltersChange={setFilters}
      onRefresh={() => void refresh()}
      selectedTraceId={selectedTraceId}
      selectedTrace={selectedTrace}
      detailLoading={detailLoading}
      detailError={detailError}
      onSelectTrace={(id) => void selectTrace(id)}
      sessions={sessions}
      selectedSessionId={selectedSessionId}
      sessionEvidence={sessionEvidence}
      sessionEvidenceLoading={sessionEvidenceLoading}
      sessionEvidenceError={sessionEvidenceError}
      onSelectSession={(id) => {
        if (id) setSelectedTraceId(null);
        void loadSessionEvidence(id);
      }}
    />
  );
}
