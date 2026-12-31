/**
 * Zentinelle AI as a product of @calliopelabs/ui: the package's Zentinelle
 * brand plus the seven-area navigation model approved on 2026-10-16
 * (docs/design/ui-overhaul-ia.md §4.1). Rows are gated by the capabilities
 * `/auth/me` returns (`view`, `mutate`, `admin`; §4.3): a row with no
 * `requires` is open to every signed-in role.
 */
import {
  activeFor,
  defineProduct,
  visibleNav,
  zentinelleBrand,
  type NavArea,
  type NavModel,
  type TabNavItem,
} from "@calliopelabs/ui";
import {
  ActivityIcon,
  BarChart3Icon,
  BellIcon,
  BotIcon,
  BrainCircuitIcon,
  ClipboardListIcon,
  FileCheckIcon,
  FileTextIcon,
  FingerprintIcon,
  GitBranchIcon,
  HistoryIcon,
  KeyRoundIcon,
  LayoutDashboardIcon,
  LibraryIcon,
  PackageCheckIcon,
  PlugIcon,
  ScaleIcon,
  ScrollTextIcon,
  ServerIcon,
  SettingsIcon,
  ShieldAlertIcon,
  ShieldCheckIcon,
  SirenIcon,
  SparklesIcon,
  TrendingUpIcon,
  UsersIcon,
  WebhookIcon,
} from "lucide-react";

/**
 * The 7 least-privilege RBAC roles of backend/zentinelle/auth/roles.py plus
 * the backwards-compatible legacy `operator` alias, mapped to the granular
 * capabilities each holds.
 */
export const ROLE_CAPABILITIES = {
  viewer: ["view"],
  auditor: ["view", "view_audit", "export_audit"],
  finops_analyst: ["view", "view_finops", "manage_budgets"],
  incident_responder: [
    "view",
    "mutate",
    "manage_incidents",
    "acknowledge_alerts",
    "resolve_alerts",
  ],
  approver: ["view", "mutate", "approve"],
  security_policy_author: ["view", "mutate", "manage_policies"],
  operator: [
    "view",
    "mutate",
    "manage_policies",
    "approve",
    "manage_incidents",
    "acknowledge_alerts",
    "resolve_alerts",
    "view_finops",
    "view_audit",
    "export_audit",
  ],
  admin: [
    "view",
    "mutate",
    "admin",
    "manage_policies",
    "approve",
    "manage_incidents",
    "acknowledge_alerts",
    "resolve_alerts",
    "view_finops",
    "manage_budgets",
    "view_audit",
    "export_audit",
    "manage_users",
    "manage_idp",
    "manage_keys",
    "manage_enrollment",
  ],
} as const;

export type Role = keyof typeof ROLE_CAPABILITIES;
export type Capability = (typeof ROLE_CAPABILITIES)[Role][number];

export const ALL_ROLES = Object.keys(ROLE_CAPABILITIES) as readonly Role[];

/**
 * Normalize a canonical (`zentinelle_auditor`) or short (`auditor`) role name
 * into a known `Role`, or `null` when unrecognized.
 */
export function normalizeRole(role?: string | null): Role | null {
  if (!role) return null;
  const cleaned = role
    .trim()
    .toLowerCase()
    .replace(/^zentinelle_/, "");
  return cleaned in ROLE_CAPABILITIES ? (cleaned as Role) : null;
}

/**
 * Resolve the effective capability list for a user by merging any server-sent
 * capabilities (`view`, `mutate`, `admin`, etc.) with the granular permissions
 * implied by their backend RBAC role.
 */
export function capabilitiesForRole(
  role?: string | null,
  baseCapabilities: readonly string[] = [],
): readonly string[] {
  const normalized = normalizeRole(role);
  const roleCaps = normalized ? ROLE_CAPABILITIES[normalized] : [];
  return Array.from(new Set([...baseCapabilities, ...roleCaps]));
}

export function hasCapability(
  capabilities: readonly string[],
  capability: string,
  role?: string | null,
): boolean {
  const effective = role
    ? capabilitiesForRole(role, capabilities)
    : capabilities;
  return effective.includes("admin") || effective.includes(capability);
}

/** Audit log export is allowed for auditor, operator, and admin — never viewer. */
export function canExportAuditLogs(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "export_audit", role);
}

export function canManagePolicies(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "manage_policies", role);
}

export function canApproveActions(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "approve", role);
}

export function canManageIncidents(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "manage_incidents", role);
}

export function canViewFinOps(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "view_finops", role);
}

export function canManageBudgets(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "manage_budgets", role);
}

export function canManageIdentity(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "manage_idp", role);
}

export function canManageKeys(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return hasCapability(capabilities, "manage_keys", role);
}

export function canManageEnrollment(
  capabilities: readonly string[],
  role?: string | null,
): boolean {
  return (
    hasCapability(capabilities, "manage_enrollment", role) ||
    hasCapability(capabilities, "mutate", role)
  );
}

export interface UiCapabilities {
  view: boolean;
  mutate: boolean;
  admin: boolean;
  exportAuditLogs: boolean;
  managePolicies: boolean;
  approveActions: boolean;
  manageIncidents: boolean;
  viewFinOps: boolean;
  manageBudgets: boolean;
  manageIdentity: boolean;
  manageKeys: boolean;
  manageEnrollment: boolean;
}

export function uiCapabilitiesFor(
  capabilities: readonly string[],
  role?: string | null,
): UiCapabilities {
  const effective = role
    ? capabilitiesForRole(role, capabilities)
    : capabilities;
  return {
    view: hasCapability(effective, "view"),
    mutate: hasCapability(effective, "mutate"),
    admin: effective.includes("admin"),
    exportAuditLogs: canExportAuditLogs(effective),
    managePolicies: canManagePolicies(effective),
    approveActions: canApproveActions(effective),
    manageIncidents: canManageIncidents(effective),
    viewFinOps: canViewFinOps(effective),
    manageBudgets: canManageBudgets(effective),
    manageIdentity: canManageIdentity(effective),
    manageKeys: canManageKeys(effective),
    manageEnrollment: canManageEnrollment(effective),
  };
}

export const ZENTINELLE_NAV: NavModel = [
  {
    key: "overview",
    label: "Overview",
    icon: LayoutDashboardIcon,
    flat: true,
    groups: [
      {
        functions: [
          {
            key: "overview",
            label: "Overview",
            href: "/dashboard",
            icon: LayoutDashboardIcon,
            also: ["/assistant"],
          },
        ],
      },
    ],
  },
  {
    key: "agents",
    label: "Agents",
    icon: BotIcon,
    groups: [
      {
        functions: [
          { key: "agents", label: "Agents", href: "/agents", icon: BotIcon },
          {
            key: "groups",
            label: "Groups",
            href: "/agents/groups",
            icon: UsersIcon,
          },
          {
            key: "approvals",
            label: "Approvals",
            href: "/agents/approvals",
            icon: ClipboardListIcon,
          },
        ],
      },
    ],
  },
  {
    key: "policies",
    label: "Policies",
    icon: ShieldCheckIcon,
    groups: [
      {
        functions: [
          {
            key: "policies",
            label: "Policies",
            href: "/policies",
            icon: ShieldCheckIcon,
          },
          {
            key: "content-rules",
            label: "Content rules",
            href: "/content-rules",
            icon: FileCheckIcon,
          },
          {
            key: "prompts",
            label: "Prompt library",
            href: "/system-prompts",
            icon: LibraryIcon,
          },
        ],
      },
    ],
  },
  {
    key: "activity",
    label: "Activity",
    icon: ActivityIcon,
    groups: [
      {
        functions: [
          {
            key: "alerts",
            label: "Alerts",
            href: "/alerts",
            icon: BellIcon,
          },
          {
            key: "incidents",
            label: "Incidents",
            href: "/incidents",
            icon: SirenIcon,
          },
          {
            key: "events",
            label: "Events",
            href: "/events",
            icon: ActivityIcon,
          },
          {
            key: "traces",
            label: "Traces",
            href: "/traces",
            icon: GitBranchIcon,
          },
          {
            key: "audit-log",
            label: "Audit log",
            href: "/audit-logs",
            icon: ScrollTextIcon,
          },
        ],
      },
    ],
  },
  {
    key: "risk",
    label: "Risk & compliance",
    icon: ScaleIcon,
    groups: [
      {
        functions: [
          {
            key: "risks",
            label: "Risks",
            href: "/risks",
            icon: ShieldAlertIcon,
            also: ["/risk"],
          },
          {
            key: "compliance",
            label: "Compliance",
            href: "/compliance",
            icon: ScaleIcon,
          },
          {
            key: "ai-bom",
            label: "AI-BOM & Assurance",
            href: "/compliance/ai-bom",
            icon: PackageCheckIcon,
          },
          {
            key: "evidence",
            label: "Evidence",
            href: "/evidence",
            icon: FileCheckIcon,
            requires: "admin",
          },
          {
            key: "reports",
            label: "Reports",
            href: "/reports",
            icon: FileTextIcon,
          },
        ],
      },
    ],
  },
  {
    key: "models",
    label: "Models & usage",
    icon: BarChart3Icon,
    groups: [
      {
        functions: [
          {
            key: "usage",
            label: "Usage",
            href: "/usage",
            icon: BarChart3Icon,
          },
          {
            key: "finops",
            label: "FinOps Insights",
            href: "/usage/finops",
            icon: TrendingUpIcon,
            requires: "view_finops",
          },
          {
            key: "models",
            label: "Models",
            href: "/models",
            icon: BrainCircuitIcon,
          },
          {
            key: "providers",
            label: "Providers",
            href: "/models/providers",
            icon: PlugIcon,
            requires: "admin",
          },
        ],
      },
    ],
  },
  {
    key: "settings",
    label: "Settings",
    icon: SettingsIcon,
    groups: [
      {
        functions: [
          {
            key: "general",
            label: "General",
            href: "/settings",
            icon: SettingsIcon,
            requires: "admin",
          },
          {
            key: "identity",
            label: "Identity & Access",
            href: "/settings/identity",
            icon: FingerprintIcon,
            requires: "admin",
          },
          {
            key: "api-keys",
            label: "API keys",
            href: "/settings/api-keys",
            icon: KeyRoundIcon,
            requires: "admin",
          },
          {
            key: "integrations",
            label: "Integrations",
            href: "/settings/astrolift",
            icon: WebhookIcon,
            requires: "admin",
          },
          {
            key: "mcp-registry",
            label: "MCP Registry",
            href: "/integrations/mcp",
            icon: ServerIcon,
            requires: "admin",
          },
          {
            key: "retention",
            label: "Data retention",
            href: "/settings/retention",
            icon: HistoryIcon,
            requires: "admin",
          },
          {
            key: "assistant",
            label: "Assistant",
            href: "/settings/assistant",
            icon: SparklesIcon,
            requires: "admin",
          },
        ],
      },
    ],
  },
];

export const zentinelle = defineProduct({
  ...zentinelleBrand,
  nav: ZENTINELLE_NAV,
});

/** The navigation a signed-in person may open, from their capabilities. */
export function navFor(capabilities: readonly string[]): NavArea[] {
  return visibleNav(ZENTINELLE_NAV, (c) => capabilities.includes(c));
}

/**
 * Rows of the approved model whose screens are not built yet. The console
 * leaves them out of the sidebar until their route exists.
 */
export const UNBUILT_ROUTES: readonly string[] = [];

interface InterimPage {
  key: string;
  label: string;
  href: string;
  requires?: string;
}

/**
 * Pages that still stand on their own but that §4.1 folds into a tab, view or
 * action of a function. Until each area's screens land, the console shows
 * them as a tab row under that function, so nothing becomes unreachable.
 * An area deletes its entries as its screens bring their own tabs.
 */
export const INTERIM_PAGES: Readonly<Record<string, readonly InterimPage[]>> =
  {};

const under = (pathname: string, href: string) =>
  pathname === href || pathname.startsWith(`${href}/`);

/**
 * The interim tab row for `pathname`: its function, then that function's
 * interim pages the person may open, with the longest matching href current.
 * Empty when the function has none. `translate` localizes the labels
 * (`useNavCopy` in ui/shell); English when absent.
 */
export function interimTabs(
  pathname: string,
  capabilities: readonly string[],
  translate?: (
    kind: "function" | "tab",
    key: string,
    fallback: string,
  ) => string,
): TabNavItem[] {
  const nav = navFor(capabilities);
  const active = activeFor(nav, pathname);
  if (!active) return [];
  const pages = (INTERIM_PAGES[active.fn] ?? []).filter(
    (p) => !p.requires || capabilities.includes(p.requires),
  );
  if (pages.length === 0) return [];
  const fn = nav
    .find((a) => a.key === active.area)
    ?.groups.flatMap((g) => g.functions)
    .find((f) => f.key === active.fn);
  if (!fn) return [];
  const rows = [{ key: fn.key, label: fn.label, href: fn.href }, ...pages];
  const current = rows
    .filter((r) => under(pathname, r.href))
    .sort((a, b) => b.href.length - a.href.length)[0];
  return rows.map((r, i) => ({
    key: r.key,
    label: translate?.(i === 0 ? "function" : "tab", r.key, r.label) ?? r.label,
    href: r.href,
    active: r === current,
  }));
}
