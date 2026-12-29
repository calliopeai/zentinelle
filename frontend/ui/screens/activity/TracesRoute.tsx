"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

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
}

const defaultClient: TracesClient = {
  list: listTraces,
  detail: getTraceDetail,
};

export interface TracesRouteProps {
  /** REST calls of lib/traces.ts; stories pass their own. */
  client?: TracesClient;
}

export function TracesRoute({ client = defaultClient }: TracesRouteProps) {
  const t = useTranslations("activity.traces");
  const [filters, setFilters] = React.useState<TraceFilters>(
    DEFAULT_TRACE_FILTERS,
  );
  const [rows, setRows] = React.useState<TraceSummary[]>([]);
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

  const listAbort = React.useRef<AbortController | null>(null);
  const detailAbort = React.useRef<AbortController | null>(null);

  const refresh = React.useCallback(async () => {
    listAbort.current?.abort();
    const controller = new AbortController();
    listAbort.current = controller;
    setLoading(true);
    try {
      const next = await client.list(
        {
          windowHours: filters.windowHours,
          agentId: filters.agentId,
          sessionId: filters.sessionId,
          limit: 50,
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setRows(next);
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
    [client, t],
  );

  React.useEffect(() => {
    return () => detailAbort.current?.abort();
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
    />
  );
}
