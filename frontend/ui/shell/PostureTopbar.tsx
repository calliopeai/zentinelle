"use client";

import { useUI } from "@calliopelabs/ui";
import { ClipboardCheckIcon, SearchIcon } from "lucide-react";
import * as React from "react";

export type SentinelPosture = "enforcing" | "shadow" | "degraded";

export interface PostureTopbarProps {
  /** Current runtime enforcement posture of the Zentinelle control plane. */
  posture?: SentinelPosture;
  /** Number of pending human-in-the-loop approvals awaiting review. */
  pendingApprovals?: number;
  /** Route for the quick approvals pill. */
  approvalsHref?: string;
  /** Opens the ⌘K command palette. */
  onOpenCommandPalette: () => void;
  className?: string;
}

const POSTURE_META: Record<
  SentinelPosture,
  {
    label: string;
    pillClass: string;
    dotClass: string;
    pulse: boolean;
  }
> = {
  enforcing: {
    label: "ENFORCING",
    pillClass: "border-success-border bg-success-bg text-success-fg",
    dotClass: "bg-success",
    pulse: true,
  },
  shadow: {
    label: "SHADOW",
    pillClass: "border-warning-border bg-warning-bg text-warning-fg",
    dotClass: "bg-warning",
    pulse: false,
  },
  degraded: {
    label: "DEGRADED",
    pillClass: "border-danger-border bg-danger-bg text-danger-fg",
    dotClass: "bg-danger",
    pulse: true,
  },
};

/**
 * Persistent Obsidian Sentinel posture strip for the shell header:
 * live enforcement posture badge, quick approvals queue pill, and
 * interactive ⌘K command palette launcher.
 */
export function PostureTopbar({
  posture = "enforcing",
  pendingApprovals,
  approvalsHref = "/agents/approvals",
  onOpenCommandPalette,
  className,
}: PostureTopbarProps) {
  const { Link } = useUI();
  const meta = POSTURE_META[posture];
  const hasPending =
    typeof pendingApprovals === "number" && pendingApprovals > 0;

  return (
    <div
      data-testid="posture-topbar"
      className={`flex min-w-0 items-center gap-2 ${className ?? ""}`}
    >
      <span
        data-testid="posture-badge"
        data-posture={posture}
        className={`hidden h-7 shrink-0 items-center gap-1.5 rounded-full border px-2.5 font-mono text-[11px] font-semibold tracking-[0.12em] md:inline-flex ${meta.pillClass}`}
      >
        <span
          aria-hidden="true"
          className={`size-2 rounded-full ${meta.dotClass} ${meta.pulse ? "animate-sentinel-posture" : ""}`}
        />
        <span>{meta.label}</span>
      </span>

      <Link
        href={approvalsHref}
        aria-label={
          hasPending
            ? `Pending approvals (${pendingApprovals})`
            : "Pending approvals"
        }
        className="border-border bg-card/80 text-foreground hover:border-primary/40 hover:bg-accent/60 focus-visible:ring-ring hidden h-7 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none sm:inline-flex"
      >
        <ClipboardCheckIcon
          aria-hidden="true"
          className="text-primary size-3.5 shrink-0"
        />
        <span className="hidden sm:inline">Approvals</span>
        {hasPending && (
          <span
            aria-hidden="true"
            className="bg-primary/15 text-primary border-primary/30 inline-flex h-4 min-w-4 items-center justify-center rounded-full border px-1 font-mono text-[10px] font-semibold tabular-nums"
          >
            {pendingApprovals > 99 ? "99+" : pendingApprovals}
          </span>
        )}
      </Link>

      <button
        type="button"
        onClick={onOpenCommandPalette}
        aria-label="Open command palette"
        className="border-border bg-card/80 text-muted-foreground hover:border-primary/40 hover:text-foreground focus-visible:ring-ring inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs transition-colors focus-visible:ring-2 focus-visible:outline-none sm:gap-2 sm:px-2.5"
      >
        <SearchIcon aria-hidden="true" className="size-3.5 shrink-0" />
        <span className="hidden lg:inline">Jump to…</span>
        <kbd className="border-border bg-muted/80 text-foreground hidden rounded border px-1.5 py-0.5 font-mono text-[10px] leading-none font-medium sm:inline">
          ⌘K
        </kbd>
      </button>
    </div>
  );
}
