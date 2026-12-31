"use client";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  type NavArea,
} from "@calliopelabs/ui";
import {
  ArrowRightIcon,
  CompassIcon,
  RocketIcon,
  SearchIcon,
} from "lucide-react";
import * as React from "react";

export interface CommandPaletteItem {
  key: string;
  label: string;
  href: string;
  section: string;
  keywords?: readonly string[];
  icon?: React.ComponentType<{ className?: string }>;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  items: readonly CommandPaletteItem[];
  onSelect: (item: CommandPaletteItem) => void;
  /** Optional initial filter query (useful for Storybook states). */
  initialQuery?: string;
}

/**
 * Derive command palette destinations from the user's capability-filtered
 * navigation tree, plus onboarding.
 */
export function buildCommandPaletteItems(
  nav: readonly NavArea[],
  includeOnboarding = true,
): CommandPaletteItem[] {
  const items: CommandPaletteItem[] = [];
  for (const area of nav) {
    for (const group of area.groups) {
      for (const fn of group.functions) {
        items.push({
          key: `${area.key}:${fn.key}`,
          label: fn.label,
          href: fn.href,
          section: area.label,
          keywords: [area.key, fn.key, fn.href, ...(fn.also ?? [])],
          icon: fn.icon,
        });
      }
    }
  }
  if (includeOnboarding) {
    items.push({
      key: "setup:onboarding",
      label: "Onboarding & Setup",
      href: "/onboarding",
      section: "Workspace",
      keywords: ["onboarding", "setup", "quickstart", "wizard"],
      icon: RocketIcon,
    });
  }
  return items;
}

/**
 * Obsidian Sentinel ⌘K command palette: instant keyboard navigation across
 * every Zentinelle control-plane route with live filtering and ↑/↓/Enter/Esc.
 */
export function CommandPalette({
  open,
  onOpenChange,
  items,
  onSelect,
  initialQuery = "",
}: CommandPaletteProps) {
  const [query, setQuery] = React.useState(initialQuery);
  const [activeIndex, setActiveIndex] = React.useState(0);
  const inputRef = React.useRef<HTMLInputElement>(null);

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((item) => {
      const haystack = [
        item.label,
        item.section,
        item.href,
        ...(item.keywords ?? []),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [items, query]);

  const safeActiveIndex =
    filtered.length > 0 ? Math.min(activeIndex, filtered.length - 1) : 0;

  const handleOpenChange = React.useCallback(
    (nextOpen: boolean) => {
      if (!nextOpen) {
        setQuery(initialQuery);
        setActiveIndex(0);
      }
      onOpenChange(nextOpen);
    },
    [initialQuery, onOpenChange],
  );

  const handleSelect = React.useCallback(
    (item: CommandPaletteItem) => {
      onSelect(item);
      handleOpenChange(false);
    },
    [onSelect, handleOpenChange],
  );

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex(
          (prev) => (prev - 1 + filtered.length) % filtered.length,
        );
      }
    } else if (event.key === "Enter") {
      const target = filtered[safeActiveIndex];
      if (target) {
        event.preventDefault();
        handleSelect(target);
      }
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="border-primary/20 bg-popover gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogTitle className="sr-only">Command palette</DialogTitle>
        <DialogDescription className="sr-only">
          Search and jump to any Zentinelle control-plane route.
        </DialogDescription>

        <div className="border-border flex items-center gap-2.5 border-b px-4 py-3">
          <SearchIcon
            aria-hidden="true"
            className="text-primary size-4 shrink-0"
          />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={handleKeyDown}
            aria-label="Search Zentinelle routes"
            placeholder="Jump to agents, policies, traces, settings…"
            className="text-foreground placeholder:text-muted-foreground w-full bg-transparent text-sm outline-none"
          />
          <kbd className="border-border bg-muted text-muted-foreground shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px]">
            ESC
          </kbd>
        </div>

        <div className="max-h-80 overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-1.5 px-4 py-10 text-center">
              <CompassIcon
                aria-hidden="true"
                className="text-muted-foreground size-6 opacity-60"
              />
              <p className="text-foreground text-sm font-medium">
                No matching routes
              </p>
              <p className="text-muted-foreground text-xs">
                Try searching for agents, policies, traces, AI-BOM, or FinOps.
              </p>
            </div>
          ) : (
            <ul aria-label="Matching routes" className="flex flex-col gap-0.5">
              {filtered.map((item, index) => {
                const Icon = item.icon ?? CompassIcon;
                const isActive = index === safeActiveIndex;
                return (
                  <li key={item.key}>
                    <button
                      type="button"
                      data-active={isActive ? "true" : undefined}
                      onMouseEnter={() => setActiveIndex(index)}
                      onClick={() => handleSelect(item)}
                      className={`focus-visible:ring-ring flex w-full items-center justify-between gap-3 rounded-md px-3 py-2 text-left text-sm transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                        isActive
                          ? "bg-primary/15 text-foreground"
                          : "text-foreground/85 hover:bg-accent/70"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2.5">
                        <Icon
                          aria-hidden="true"
                          className={`size-4 shrink-0 ${isActive ? "text-primary" : "text-muted-foreground"}`}
                        />
                        <span className="truncate font-medium">
                          {item.label}
                        </span>
                        <span className="text-muted-foreground hidden font-mono text-[10px] tracking-wider uppercase sm:inline">
                          {item.section}
                        </span>
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        <span className="text-muted-foreground font-mono text-xs">
                          {item.href}
                        </span>
                        {isActive && (
                          <ArrowRightIcon
                            aria-hidden="true"
                            className="text-primary size-3.5"
                          />
                        )}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="border-border bg-muted/40 text-muted-foreground flex items-center justify-between border-t px-4 py-2 font-mono text-[11px]">
          <div className="flex items-center gap-3">
            <span>↑↓ Navigate</span>
            <span>↵ Open</span>
            <span>ESC Close</span>
          </div>
          <span>{filtered.length} routes</span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
