"use client";

import {
  AppShell,
  Button,
  RailPanel,
  Sidebar,
  TabNav,
  UserMenu,
  activeFor,
  localizeNav,
  useRailState,
  useRailWidth,
  useUI,
  type TabNavItem,
} from "@calliopelabs/ui";
import {
  BookOpenIcon,
  LanguagesIcon,
  PaletteIcon,
  SparklesIcon,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { navFor } from "../product";
import { AppearanceDialog } from "./AppearanceDialog";
import { AssistantPlaceholder } from "./AssistantPlaceholder";
import { CommandPalette, buildCommandPaletteItems } from "./CommandPalette";
import { LanguageDialog, type LanguageOption } from "./LanguageDialog";
import { useNavCopy } from "./nav-copy";
import { PostureTopbar, type SentinelPosture } from "./PostureTopbar";
import { TenantSwitcher, type TenantMembershipOption } from "./TenantSwitcher";

export interface ShellLabels {
  assistant: string;
  language: string;
  appearance: string;
  documentation: string;
}

export interface ZentinelleShellProps {
  /** The current path, from the router; picks the active row. */
  pathname: string;
  /** `/auth/me` capabilities (`view`, `mutate`, `admin`): rows the person cannot open are not shown. */
  capabilities: readonly string[];
  user: { name: string; email: string };
  locale: string;
  locales: readonly LanguageOption[];
  onLocaleChange: (locale: string) => void;
  onSignOut: () => void;
  /** Nav labels (`localizeNav`). The catalog's `shell.nav` when absent. */
  translate?: (
    kind: "area" | "group" | "function",
    key: string,
    fallback: string,
  ) => string;
  /** Overrides of the catalog's `shell` labels. */
  labels?: Partial<ShellLabels>;
  /** The assistant dock's content. A placeholder until zentinelle#447 lands. */
  assistant?: React.ReactNode;
  documentationHref?: string;
  /** Before anything is stored: whether the dock starts hidden. Stored state wins. */
  defaultAssistantHidden?: boolean;
  /** Row hrefs to leave out of the sidebar, such as functions whose screens are not built yet. */
  hiddenRoutes?: readonly string[];
  /** A tab row in the header, for pages that do not draw their own yet. */
  tabs?: readonly TabNavItem[];
  tabsLabel?: string;
  /** Active tenant memberships for the header multi-tenant switcher. */
  tenants?: readonly TenantMembershipOption[];
  activeTenantId?: string | null;
  onTenantSwitch?: (tenantId: string) => Promise<void> | void;
  switchingTenant?: boolean;
  /** Runtime enforcement posture shown in the persistent posture topbar. */
  posture?: SentinelPosture;
  /** Pending human-in-the-loop approvals shown in the topbar pill. */
  pendingApprovals?: number;
  /** Router navigation handler used by the ⌘K command palette. */
  onNavigate?: (href: string) => void;
  children: React.ReactNode;
}

function SentinelBrandLockup({ collapsed = false }: { collapsed?: boolean }) {
  const { Link } = useUI();
  if (collapsed) {
    return (
      <Link
        href="/dashboard"
        aria-label="Zentinelle"
        className="focus-visible:ring-ring flex size-8 items-center justify-center rounded-lg border border-cyan-400/30 bg-cyan-400/10 shadow-[0_0_16px_rgba(34,211,238,0.22)] transition-shadow hover:shadow-[0_0_20px_rgba(34,211,238,0.38)] focus-visible:ring-2 focus-visible:outline-none"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- static brand mark works in both Next.js and Storybook */}
        <img
          src="/logo-icon.svg"
          alt=""
          width={18}
          height={18}
          className="size-4.5"
        />
      </Link>
    );
  }
  return (
    <Link
      href="/dashboard"
      className="focus-visible:ring-ring group flex min-w-0 items-center gap-2.5 rounded-lg py-0.5 focus-visible:ring-2 focus-visible:outline-none"
    >
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg border border-cyan-400/30 bg-cyan-400/10 shadow-[0_0_16px_rgba(34,211,238,0.22)] transition-shadow group-hover:shadow-[0_0_22px_rgba(34,211,238,0.38)]">
        {/* eslint-disable-next-line @next/next/no-img-element -- static brand mark works in both Next.js and Storybook */}
        <img
          src="/logo-icon.svg"
          alt=""
          width={18}
          height={18}
          className="size-4.5"
        />
      </span>
      <span className="flex min-w-0 flex-col leading-none">
        <span className="flex items-center gap-1.5">
          <span className="font-head text-sidebar-foreground truncate text-sm font-semibold tracking-[0.12em] uppercase">
            Zentinelle
          </span>
          <span className="shrink-0 rounded border border-cyan-400/30 bg-cyan-400/10 px-1 py-0.5 font-mono text-[9px] leading-none font-semibold tracking-[0.14em] text-cyan-300 uppercase">
            Sentinel
          </span>
        </span>
      </span>
    </Link>
  );
}

/**
 * The Zentinelle AI console frame (ui-overhaul-ia §5): the seven areas on
 * the navy sidebar, filtered by role; the content; the assistant docked on
 * the right (400px, 320 to 560, collapsing to nothing, full width on demand,
 * `]` or the header button). Pure: path, person and callbacks come in from
 * the route layout, so it renders the same in Storybook and in Next.
 */
export function ZentinelleShell({
  pathname,
  capabilities,
  user,
  locale,
  locales,
  onLocaleChange,
  onSignOut,
  translate,
  labels: labelOverrides,
  assistant,
  documentationHref = "https://zentinelle.dev",
  defaultAssistantHidden = false,
  hiddenRoutes,
  tabs,
  tabsLabel,
  tenants,
  activeTenantId,
  onTenantSwitch,
  switchingTenant,
  posture = "enforcing",
  pendingApprovals,
  onNavigate,
  children,
}: ZentinelleShellProps) {
  const t = useTranslations("shell");
  const navCopy = useNavCopy();
  const localize = translate ?? navCopy;
  const labels: ShellLabels = {
    assistant: t("assistant"),
    language: t("language"),
    appearance: t("appearance"),
    documentation: t("documentation"),
    ...labelOverrides,
  };
  const nav = React.useMemo(() => {
    let visible = navFor(capabilities);
    if (hiddenRoutes?.length) {
      visible = visible
        .map((area) => ({
          ...area,
          groups: area.groups
            .map((g) => ({
              ...g,
              functions: g.functions.filter(
                (f) => !hiddenRoutes.includes(f.href),
              ),
            }))
            .filter((g) => g.functions.length > 0),
        }))
        .filter((area) => area.groups.length > 0);
    }
    return localizeNav(visible, localize);
  }, [capabilities, localize, hiddenRoutes]);
  const active = activeFor(nav, pathname);

  const [sidebarCollapsed, setSidebarCollapsed] = useRailState(
    "zentinelle.shell.main",
  );
  const [dockHidden, setDockHidden] = useRailState(
    "zentinelle.shell.assistant",
    () => defaultAssistantHidden,
  );
  const [dockWidth, setDockWidth] = useRailWidth(
    "zentinelle.shell.assistant.width",
    400,
    { min: 320, max: 560 },
  );
  const [dockFull, setDockFull] = React.useState(false);
  const [dialog, setDialog] = React.useState<"language" | "appearance" | null>(
    null,
  );
  const [commandOpen, setCommandOpen] = React.useState(false);

  const commandItems = React.useMemo(
    () => buildCommandPaletteItems(nav),
    [nav],
  );

  React.useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (
        (event.metaKey || event.ctrlKey) &&
        event.key.toLowerCase() === "k" &&
        !event.altKey
      ) {
        event.preventDefault();
        setCommandOpen((prev) => !prev);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <>
      <AppShell
        onToggleSidebar={() => setSidebarCollapsed(!sidebarCollapsed)}
        onToggleRightRail={() => setDockHidden(!dockHidden)}
        header={
          <div className="flex w-full min-w-0 items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-3">
              {tabs && tabs.length > 0 && (
                <TabNav
                  tabs={tabs}
                  label={tabsLabel ?? t("pages")}
                  className="-my-2 border-b-0 px-0 md:px-0"
                />
              )}
              <PostureTopbar
                posture={posture}
                pendingApprovals={pendingApprovals}
                onOpenCommandPalette={() => setCommandOpen(true)}
              />
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {tenants && tenants.length > 0 && (
                <TenantSwitcher
                  tenants={tenants}
                  activeTenantId={activeTenantId}
                  onSwitch={onTenantSwitch}
                  switching={switchingTenant}
                />
              )}
              {/* Beside the content only: below md the shell's top bar opens the dock as a drawer. */}
              <Button
                size="sm"
                variant={dockHidden ? "outline" : "secondary"}
                aria-pressed={!dockHidden}
                title={t("assistantShortcut", { label: labels.assistant })}
                onClick={() => setDockHidden(!dockHidden)}
                className="hidden md:inline-flex"
              >
                <SparklesIcon aria-hidden /> {labels.assistant}
              </Button>
            </div>
          </div>
        }
        sidebar={
          <Sidebar
            nav={nav}
            active={active}
            collapsed={sidebarCollapsed}
            onCollapsedChange={setSidebarCollapsed}
            header={<SentinelBrandLockup />}
            headerCollapsed={<SentinelBrandLockup collapsed />}
            footer={
              <UserMenu
                name={user.name}
                email={user.email}
                collapsed={sidebarCollapsed}
                onSignOut={onSignOut}
                groups={[
                  [
                    {
                      label: t("languageItem", {
                        label: labels.language,
                        language:
                          locales.find((l) => l.value === locale)?.label ??
                          locale,
                      }),
                      icon: LanguagesIcon,
                      onSelect: () => setDialog("language"),
                    },
                    {
                      label: labels.appearance,
                      icon: PaletteIcon,
                      onSelect: () => setDialog("appearance"),
                    },
                  ],
                  [
                    {
                      label: labels.documentation,
                      icon: BookOpenIcon,
                      href: documentationHref,
                    },
                  ],
                ]}
              />
            }
          />
        }
        rightRail={
          <RailPanel
            label={labels.assistant}
            collapsed={dockHidden}
            onCollapsedChange={setDockHidden}
            collapsedMode="hidden"
            width={dockWidth}
            minWidth={320}
            maxWidth={560}
            onWidthChange={setDockWidth}
            expanded={dockFull}
            onExpandedChange={setDockFull}
          >
            {assistant ?? <AssistantPlaceholder />}
          </RailPanel>
        }
        rightRailLabel={labels.assistant}
        rightRailExpanded={dockFull && !dockHidden}
      >
        {children}
      </AppShell>
      <LanguageDialog
        open={dialog === "language"}
        onOpenChange={(open) => setDialog(open ? "language" : null)}
        locale={locale}
        locales={locales}
        onLocaleChange={onLocaleChange}
        title={labels.language}
      />
      <AppearanceDialog
        open={dialog === "appearance"}
        onOpenChange={(open) => setDialog(open ? "appearance" : null)}
        title={labels.appearance}
      />
      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        items={commandItems}
        onSelect={(item) => {
          if (onNavigate) {
            onNavigate(item.href);
          } else if (typeof window !== "undefined") {
            window.location.assign(item.href);
          }
        }}
      />
    </>
  );
}
