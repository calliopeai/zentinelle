"use client";

import * as React from "react";

import { useCapabilities } from "@/components/PermissionGuard";
import {
  downloadFocusExport,
  fetchFinOpsInsights,
  fetchIngestMetering,
  type FinOpsInsightsPayload,
  type IngestMeteringPayload,
} from "@/lib/finops";
import { canViewFinOps } from "@/ui/product";
import { FinOpsInsightsScreen } from "@/ui/screens/usage/FinOpsInsightsScreen";

export default function FinOpsInsightsPage() {
  const capabilities = useCapabilities();
  const allowed = canViewFinOps(capabilities);
  const [windowDays, setWindowDays] = React.useState(30);
  const [insights, setInsights] = React.useState<FinOpsInsightsPayload | null>(
    null,
  );
  const [metering, setMetering] = React.useState<IngestMeteringPayload | null>(
    null,
  );
  const [loading, setLoading] = React.useState(allowed);
  const [error, setError] = React.useState<{ message: string } | null>(null);
  const [exporting, setExporting] = React.useState<"csv" | "json" | null>(null);
  const [exportError, setExportError] = React.useState<string | null>(null);

  const loadData = React.useCallback(
    async (days: number) => {
      if (!allowed) return;
      setLoading(true);
      setError(null);
      try {
        const [insightsRes, meteringRes] = await Promise.all([
          fetchFinOpsInsights(days),
          fetchIngestMetering(days).catch(() => null),
        ]);
        setInsights(insightsRes);
        setMetering(meteringRes);
      } catch (err) {
        setError({
          message:
            err instanceof Error
              ? err.message
              : "Failed to load FinOps insights",
        });
      } finally {
        setLoading(false);
      }
    },
    [allowed],
  );

  React.useEffect(() => {
    if (!allowed) return;
    let cancelled = false;
    Promise.all([
      fetchFinOpsInsights(windowDays),
      fetchIngestMetering(windowDays).catch(() => null),
    ])
      .then(([insightsRes, meteringRes]) => {
        if (!cancelled) {
          setInsights(insightsRes);
          setMetering(meteringRes);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError({
            message:
              err instanceof Error
                ? err.message
                : "Failed to load FinOps insights",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [windowDays, allowed]);

  const handleExportFocus = React.useCallback(
    async (format: "csv" | "json") => {
      setExporting(format);
      setExportError(null);
      try {
        await downloadFocusExport(format, windowDays);
      } catch (err) {
        setExportError(
          err instanceof Error ? err.message : "Failed to export FOCUS 1.1",
        );
      } finally {
        setExporting(null);
      }
    },
    [windowDays],
  );

  return (
    <FinOpsInsightsScreen
      capabilities={capabilities}
      windowDays={windowDays}
      onWindowDaysChange={setWindowDays}
      insights={insights}
      metering={metering}
      loading={loading}
      error={error}
      exporting={exporting}
      exportError={exportError}
      onRefresh={() => {
        void loadData(windowDays);
      }}
      onExportFocus={handleExportFocus}
    />
  );
}
