"use client";

import * as React from "react";

import { useCapabilities } from "@/components/PermissionGuard";
import {
  fetchAiBom,
  fetchGdprDsar,
  fetchWormCheckpoint,
  triggerJsonDownload,
  type CycloneDxAiBom,
  type GdprDsarBundle,
  type WormAuditCheckpoint,
} from "@/lib/ai-bom-assurance";
import { AiBomAssuranceScreen } from "@/ui/screens/compliance/AiBomAssuranceScreen";

export default function AiBomAssurancePage() {
  const capabilities = useCapabilities();
  const [windowDays, setWindowDays] = React.useState(30);

  const [bom, setBom] = React.useState<CycloneDxAiBom | null>(null);
  const [bomLoading, setBomLoading] = React.useState(true);
  const [bomError, setBomError] = React.useState<{ message: string } | null>(
    null,
  );

  const [checkpoint, setCheckpoint] =
    React.useState<WormAuditCheckpoint | null>(null);
  const [checkpointHistory, setCheckpointHistory] = React.useState<
    WormAuditCheckpoint[]
  >([]);
  const [checkpointLoading, setCheckpointLoading] = React.useState(false);
  const [checkpointError, setCheckpointError] = React.useState<{
    message: string;
  } | null>(null);

  const loadBom = React.useCallback(async (days: number) => {
    setBomLoading(true);
    setBomError(null);
    try {
      const data = await fetchAiBom(days);
      setBom(data);
    } catch (err) {
      setBomError({
        message: err instanceof Error ? err.message : "Failed to load AI-BOM",
      });
    } finally {
      setBomLoading(false);
    }
  }, []);

  const verifyCheckpoint = React.useCallback(async (days: number) => {
    setCheckpointLoading(true);
    setCheckpointError(null);
    try {
      const data = await fetchWormCheckpoint(days);
      setCheckpoint(data);
      setCheckpointHistory((prev) => [data, ...prev].slice(0, 12));
    } catch (err) {
      setCheckpointError({
        message:
          err instanceof Error
            ? err.message
            : "Failed to verify WORM checkpoint",
      });
    } finally {
      setCheckpointLoading(false);
    }
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    fetchAiBom(windowDays)
      .then((data) => {
        if (!cancelled) {
          setBom(data);
          setBomError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setBomError({
            message:
              err instanceof Error ? err.message : "Failed to load AI-BOM",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setBomLoading(false);
      });

    fetchWormCheckpoint(windowDays)
      .then((data) => {
        if (!cancelled) {
          setCheckpoint(data);
          setCheckpointHistory((prev) => [data, ...prev].slice(0, 12));
          setCheckpointError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setCheckpointError({
            message:
              err instanceof Error
                ? err.message
                : "Failed to verify WORM checkpoint",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setCheckpointLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [windowDays]);

  const handleDownloadBom = React.useCallback(() => {
    if (!bom) return;
    triggerJsonDownload(
      `zentinelle-ai-bom-${bom.metadata.component?.name ?? "tenant"}.cdx.json`,
      bom,
    );
  }, [bom]);

  const handleExportDsar = React.useCallback(async (userId: string) => {
    return fetchGdprDsar(userId);
  }, []);

  const handleDownloadDsar = React.useCallback(
    (userId: string, bundle: GdprDsarBundle) => {
      const safe = userId.replace(/[^A-Za-z0-9._-]+/g, "_");
      triggerJsonDownload(`zentinelle-dsar-${safe}.json`, bundle);
    },
    [],
  );

  return (
    <AiBomAssuranceScreen
      capabilities={capabilities}
      windowDays={windowDays}
      onWindowDaysChange={setWindowDays}
      bom={bom}
      bomLoading={bomLoading}
      bomError={bomError}
      checkpoint={checkpoint}
      checkpointHistory={checkpointHistory}
      checkpointLoading={checkpointLoading}
      checkpointError={checkpointError}
      onRefreshBom={() => {
        void loadBom(windowDays);
      }}
      onDownloadBom={handleDownloadBom}
      onVerifyCheckpoint={() => verifyCheckpoint(windowDays)}
      onExportDsar={handleExportDsar}
      onDownloadDsar={handleDownloadDsar}
    />
  );
}
