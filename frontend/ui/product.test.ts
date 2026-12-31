import { activeFor } from "@calliopelabs/ui";
import { describe, expect, it } from "vitest";

import en from "@/messages/en.json";

import {
  ALL_ROLES,
  INTERIM_PAGES,
  ROLE_CAPABILITIES,
  ZENTINELLE_NAV,
  canApproveActions,
  canExportAuditLogs,
  canManageBudgets,
  canManageIdentity,
  canManageIncidents,
  canManagePolicies,
  canViewFinOps,
  capabilitiesForRole,
  interimTabs,
  navFor,
  normalizeRole,
  uiCapabilitiesFor,
  zentinelle,
} from "./product";

const functionsOf = (nav: ReturnType<typeof navFor>) =>
  nav.flatMap((a) => a.groups.flatMap((g) => g.functions.map((f) => f.key)));

describe("Zentinelle navigation (ui-overhaul-ia §4)", () => {
  it("has the seven approved areas, in order", () => {
    expect(ZENTINELLE_NAV.map((a) => a.label)).toEqual([
      "Overview",
      "Agents",
      "Policies",
      "Activity",
      "Risk & compliance",
      "Models & usage",
      "Settings",
    ]);
    expect(zentinelle.name).toBe("Zentinelle AI");
  });

  it("hides admin rows, and the Settings area, from non-admin roles", () => {
    for (const role of [
      "viewer",
      "auditor",
      "finops_analyst",
      "incident_responder",
      "approver",
      "security_policy_author",
      "operator",
    ] as const) {
      const nav = navFor(ROLE_CAPABILITIES[role]);
      expect(nav.map((a) => a.key)).not.toContain("settings");
      expect(functionsOf(nav)).not.toContain("evidence");
      expect(functionsOf(nav)).not.toContain("providers");
      expect(functionsOf(nav)).not.toContain("identity");
      expect(functionsOf(nav)).toContain("approvals");
    }
    const adminFns = functionsOf(navFor(ROLE_CAPABILITIES.admin));
    expect(adminFns).toContain("identity");
    expect(adminFns).toContain("mcp-registry");
    expect(adminFns).toContain("ai-bom");
    expect(adminFns).toContain("finops");
    expect(adminFns).toHaveLength(28);

    // FinOps Insights respects view_finops capability
    expect(functionsOf(navFor(ROLE_CAPABILITIES.finops_analyst))).toContain(
      "finops",
    );
    expect(functionsOf(navFor(ROLE_CAPABILITIES.viewer))).not.toContain(
      "finops",
    );
    expect(functionsOf(navFor(ROLE_CAPABILITIES.viewer))).toContain("ai-bom");
  });

  it("keeps the Astrolift deeplinks inside their areas", () => {
    const nav = navFor(ROLE_CAPABILITIES.viewer);
    expect(activeFor(nav, "/agents/a-7f3c/activity")).toEqual({
      area: "agents",
      fn: "agents",
    });
    expect(activeFor(nav, "/risk")).toEqual({ area: "risk", fn: "risks" });
    expect(activeFor(nav, "/assistant")).toEqual({
      area: "overview",
      fn: "overview",
    });
    expect(activeFor(nav, "/agents/approvals")?.fn).toBe("approvals");
  });
});

describe("navigation copy", () => {
  const copy = en.shell.nav as Record<string, Record<string, string>>;

  it("names every area, function and interim tab in en as the model does", () => {
    for (const area of ZENTINELLE_NAV) {
      expect(copy.areas[area.key], area.key).toBe(area.label);
      for (const fn of area.groups.flatMap((g) => g.functions)) {
        expect(copy.functions[fn.key], fn.key).toBe(fn.label);
      }
    }
    for (const page of Object.values(INTERIM_PAGES).flat()) {
      expect(copy.tabs[page.key], page.key).toBe(page.label);
    }
  });
});

describe("7-role granular RBAC helpers", () => {
  it("defines all 7 least-privilege roles plus the legacy operator alias", () => {
    expect(ALL_ROLES).toEqual(
      expect.arrayContaining([
        "admin",
        "security_policy_author",
        "approver",
        "incident_responder",
        "finops_analyst",
        "auditor",
        "viewer",
        "operator",
      ]),
    );
    expect(ALL_ROLES).toHaveLength(8);
  });

  it("normalizes canonical zentinelle_* and short role names", () => {
    expect(normalizeRole("zentinelle_auditor")).toBe("auditor");
    expect(normalizeRole("security_policy_author")).toBe(
      "security_policy_author",
    );
    expect(normalizeRole("ZENTINELLE_ADMIN")).toBe("admin");
    expect(normalizeRole("unknown_role")).toBeNull();
    expect(normalizeRole(null)).toBeNull();
  });

  it("allows exportAuditLogs for auditor, operator, and admin — not viewer", () => {
    expect(canExportAuditLogs(ROLE_CAPABILITIES.auditor)).toBe(true);
    expect(canExportAuditLogs(ROLE_CAPABILITIES.operator)).toBe(true);
    expect(canExportAuditLogs(ROLE_CAPABILITIES.admin)).toBe(true);

    expect(canExportAuditLogs(ROLE_CAPABILITIES.viewer)).toBe(false);
    expect(canExportAuditLogs(ROLE_CAPABILITIES.finops_analyst)).toBe(false);
    expect(canExportAuditLogs(ROLE_CAPABILITIES.approver)).toBe(false);
    expect(canExportAuditLogs(ROLE_CAPABILITIES.security_policy_author)).toBe(
      false,
    );
    expect(canExportAuditLogs(ROLE_CAPABILITIES.incident_responder)).toBe(
      false,
    );
  });

  it("maps least-privilege capabilities accurately per role", () => {
    expect(canManagePolicies(ROLE_CAPABILITIES.security_policy_author)).toBe(
      true,
    );
    expect(canManagePolicies(ROLE_CAPABILITIES.approver)).toBe(false);

    expect(canApproveActions(ROLE_CAPABILITIES.approver)).toBe(true);
    expect(canApproveActions(ROLE_CAPABILITIES.security_policy_author)).toBe(
      false,
    );

    expect(canManageIncidents(ROLE_CAPABILITIES.incident_responder)).toBe(true);
    expect(canManageIncidents(ROLE_CAPABILITIES.auditor)).toBe(false);

    expect(canViewFinOps(ROLE_CAPABILITIES.finops_analyst)).toBe(true);
    expect(canManageBudgets(ROLE_CAPABILITIES.finops_analyst)).toBe(true);
    expect(canManageBudgets(ROLE_CAPABILITIES.operator)).toBe(false);

    expect(canManageIdentity(ROLE_CAPABILITIES.admin)).toBe(true);
    expect(canManageIdentity(ROLE_CAPABILITIES.operator)).toBe(false);
  });

  it("merges backend role permissions when /auth/me only returns coarse capabilities", () => {
    const auditorCaps = capabilitiesForRole("zentinelle_auditor", ["view"]);
    expect(auditorCaps).toContain("export_audit");
    expect(uiCapabilitiesFor(["view"], "zentinelle_auditor")).toMatchObject({
      view: true,
      mutate: false,
      admin: false,
      exportAuditLogs: true,
      managePolicies: false,
    });
  });
});

describe("interim tabs", () => {
  const admin = ROLE_CAPABILITIES.admin;

  it("are empty now that every area has its screens", () => {
    expect(interimTabs("/agents", admin)).toEqual([]);
    expect(
      interimTabs("/settings/retention", ROLE_CAPABILITIES.viewer),
    ).toEqual([]);
  });
});
