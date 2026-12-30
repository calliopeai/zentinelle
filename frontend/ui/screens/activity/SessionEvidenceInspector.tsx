import { Button, DefinitionList, StatusBadge } from "@calliopelabs/ui";
import {
  CheckIcon,
  CopyIcon,
  DownloadIcon,
  ShieldCheckIcon,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import {
  sessionEvidenceDownloadUrl,
  type SessionEvidence,
  type SessionTimelineEntry,
} from "@/lib/sessions";

import { formatDateTime } from "../../shared/format";

export interface SessionEvidenceInspectorProps {
  sessionId: string | null;
  evidence: SessionEvidence | null;
  loading?: boolean;
  error?: string;
}

function decisionTone(
  entry: SessionTimelineEntry,
): "ok" | "error" | "warn" | "muted" {
  const decision = (entry.decision ?? "").toLowerCase();
  if (
    decision === "deny" ||
    decision === "denied" ||
    decision === "block" ||
    decision === "blocked"
  ) {
    return "error";
  }
  if (entry.kind === "approval_hold" || decision === "ask") {
    return "warn";
  }
  if (
    decision === "allow" ||
    decision === "allowed" ||
    entry.kind === "task_outcome"
  ) {
    return entry.assertions_passed === false || entry.status === "failed"
      ? "error"
      : "ok";
  }
  return "muted";
}

function outcomeTone(
  outcome: string | null,
): "ok" | "error" | "warn" | "muted" {
  if (!outcome) return "muted";
  const lower = outcome.toLowerCase();
  if (lower === "passed" || lower === "success" || lower === "completed") {
    return "ok";
  }
  if (lower === "failed" || lower === "error" || lower === "blocked") {
    return "error";
  }
  return "warn";
}

function formatCost(costUsd: number): string {
  if (!Number.isFinite(costUsd) || costUsd <= 0) return "$0.00";
  if (costUsd < 0.01) return `$${costUsd.toFixed(6)}`;
  return `$${costUsd.toFixed(4)}`;
}

/**
 * Inline inspector for Retained Session Evidence (#500): displays deterministic
 * SHA-256 evidence_digest, OpenInference harness correlation, tools invoked,
 * policy decisions, correlated timeline, and copy/download JSON actions.
 */
export function SessionEvidenceInspector({
  sessionId,
  evidence,
  loading = false,
  error = "",
}: SessionEvidenceInspectorProps) {
  const t = useTranslations("activity.traces.evidence");
  const [copiedJson, setCopiedJson] = React.useState(false);
  const [copiedDigest, setCopiedDigest] = React.useState(false);

  const copyText = React.useCallback(
    async (text: string, onDone: (v: boolean) => void) => {
      try {
        await navigator.clipboard?.writeText(text);
        onDone(true);
        window.setTimeout(() => onDone(false), 1800);
      } catch {
        onDone(false);
      }
    },
    [],
  );

  const downloadBundle = React.useCallback(() => {
    if (!evidence) return;
    if (typeof URL.createObjectURL === "function") {
      const blob = new Blob([JSON.stringify(evidence, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `zentinelle-session-${evidence.session_id.replace(/[^A-Za-z0-9._-]+/g, "_")}.evidence.json`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      return;
    }
    window.location.assign(sessionEvidenceDownloadUrl(evidence.session_id));
  }, [evidence]);

  if (!sessionId) {
    return <p className="text-sm text-muted-foreground">{t("noSession")}</p>;
  }

  if (loading) {
    return (
      <p className="text-sm text-muted-foreground" role="status">
        {t("loading")}
      </p>
    );
  }

  if (error) {
    return (
      <p className="text-sm text-destructive" role="alert">
        {error}
      </p>
    );
  }

  if (!evidence) {
    return <p className="text-sm text-muted-foreground">{t("noSession")}</p>;
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="muted">{evidence.harness}</StatusBadge>
          {evidence.outcome && (
            <StatusBadge tone={outcomeTone(evidence.outcome)}>
              {evidence.outcome}
            </StatusBadge>
          )}
          <span className="font-mono text-[11px] text-muted-foreground">
            {evidence.schema}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() =>
              void copyText(JSON.stringify(evidence, null, 2), setCopiedJson)
            }
          >
            {copiedJson ? (
              <CheckIcon className="size-3.5" aria-hidden />
            ) : (
              <CopyIcon className="size-3.5" aria-hidden />
            )}
            {copiedJson ? t("copiedJson") : t("copyJson")}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={downloadBundle}
          >
            <DownloadIcon className="size-3.5" aria-hidden />
            {t("downloadJson")}
          </Button>
        </div>
      </div>

      <div className="flex flex-col gap-1.5 rounded-md border bg-muted/30 p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <ShieldCheckIcon className="size-3.5" aria-hidden />
            {t("digestLabel")}
          </span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() =>
              void copyText(evidence.evidence_digest, setCopiedDigest)
            }
          >
            {copiedDigest ? (
              <CheckIcon className="size-3.5" aria-hidden />
            ) : (
              <CopyIcon className="size-3.5" aria-hidden />
            )}
            {copiedDigest ? t("copiedDigest") : t("copyDigest")}
          </Button>
        </div>
        <code
          data-testid="session-evidence-digest"
          className="break-all font-mono text-xs text-foreground"
        >
          {evidence.evidence_digest}
        </code>
      </div>

      <DefinitionList
        columns={2}
        items={[
          {
            term: t("harness"),
            description: (
              <span className="font-mono text-xs">{evidence.harness}</span>
            ),
          },
          {
            term: t("tokens"),
            description: (
              <span className="font-mono text-xs">
                {evidence.total_tokens.toLocaleString()}
              </span>
            ),
          },
          {
            term: t("cost"),
            description: (
              <span className="font-mono text-xs">
                {formatCost(evidence.total_cost_usd)}
              </span>
            ),
          },
          {
            term: t("decisions"),
            description: (
              <span className="flex flex-wrap gap-1">
                <StatusBadge tone="ok">
                  {t("allowed", { count: evidence.policy_decisions.allowed })}
                </StatusBadge>
                <StatusBadge
                  tone={
                    evidence.policy_decisions.denied > 0 ? "error" : "muted"
                  }
                >
                  {t("denied", { count: evidence.policy_decisions.denied })}
                </StatusBadge>
                <StatusBadge
                  tone={evidence.policy_decisions.ask > 0 ? "warn" : "muted"}
                >
                  {t("ask", { count: evidence.policy_decisions.ask })}
                </StatusBadge>
              </span>
            ),
          },
          {
            term: t("models"),
            description: evidence.models_used.length ? (
              <span className="font-mono text-xs">
                {evidence.models_used.join(", ")}
              </span>
            ) : (
              <span className="text-xs text-muted-foreground">{t("none")}</span>
            ),
          },
          {
            term: t("tools"),
            description: evidence.tools_invoked.length ? (
              <div className="flex flex-wrap gap-1">
                {evidence.tools_invoked.map((tool) => (
                  <span
                    key={tool}
                    className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px]"
                  >
                    {tool}
                  </span>
                ))}
              </div>
            ) : (
              <span className="text-xs text-muted-foreground">{t("none")}</span>
            ),
          },
        ]}
      />

      <section aria-label={t("timelineHeading")}>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {t("timelineHeading")} ({evidence.timeline.length})
        </h3>
        {evidence.timeline.length === 0 ? (
          <p className="text-xs text-muted-foreground">{t("emptyTimeline")}</p>
        ) : (
          <ol className="flex flex-col divide-y rounded-md border">
            {evidence.timeline.map((entry, index) => (
              <li
                key={`${entry.event_id ?? entry.span_id ?? entry.occurred_at}-${index}`}
                className="flex flex-col gap-1 px-3 py-2 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StatusBadge tone={decisionTone(entry)}>
                      {entry.kind}
                    </StatusBadge>
                    {entry.openinference_span_kind && (
                      <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px]">
                        openinference={entry.openinference_span_kind}
                      </span>
                    )}
                    <span className="font-mono font-medium">
                      {entry.span_name || entry.tool_name || entry.event_type}
                    </span>
                    {entry.decision && (
                      <span className="font-mono text-[11px] text-muted-foreground">
                        → {entry.decision}
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {entry.occurred_at
                      ? formatDateTime(entry.occurred_at)
                      : "–"}
                  </span>
                </div>
                {(entry.model || entry.tool_name || entry.reason) && (
                  <div className="flex flex-wrap gap-2 text-[11px] text-muted-foreground">
                    {entry.model && (
                      <span className="font-mono">model={entry.model}</span>
                    )}
                    {entry.tool_name && (
                      <span className="font-mono">tool={entry.tool_name}</span>
                    )}
                    {entry.reason && <span>{entry.reason}</span>}
                  </div>
                )}
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
