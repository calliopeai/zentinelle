import type { CreatePolicyInput } from "@/graphql/policies/types";
import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

export interface PolicyManifestSpec {
  name: string;
  policy_type: string;
  enforcement: string;
  scope_type: string;
  priority: number;
  enabled: boolean;
  config: Record<string, unknown>;
  description: string;
}

export interface PolicyManifest {
  version: string;
  tenant_id?: string;
  policies: PolicyManifestSpec[];
}

export interface PolicyManifestDiffUpdate {
  name: string;
  changes: Record<string, { before: unknown; after: unknown }>;
}

export interface PolicyManifestDiff {
  create: PolicyManifestSpec[];
  update: PolicyManifestDiffUpdate[];
  unchanged: string[];
  orphan: string[];
}

export interface PolicyManifestDiffResponse {
  tenant_id: string;
  diff: PolicyManifestDiff;
}

export interface PolicySimulationScenario {
  action: string;
  context?: Record<string, unknown>;
  agent_type?: string;
  user_id?: string | null;
}

export interface PolicySimulationPolicyOutcome {
  name: string;
  policy_type: string;
  enforcement: string;
  passed: boolean;
  message: string | null;
}

export interface PolicySimulationEvaluation {
  allowed: boolean;
  decision: "allow" | "deny";
  reasons: string[];
  warnings: string[];
  policies_evaluated: PolicySimulationPolicyOutcome[];
}

export interface PolicySimulationScenarioResult {
  scenario: {
    action: string;
    context: Record<string, unknown>;
    agent_type: string;
  };
  before: PolicySimulationEvaluation;
  after: PolicySimulationEvaluation;
  changed: boolean;
}

export interface PolicyManifestSimulateResponse {
  total_scenarios: number;
  changed_count: number;
  results: PolicySimulationScenarioResult[];
}

export interface PolicyManifestApplyResponse {
  tenant_id: string;
  dry_run: boolean;
  prune: boolean;
  applied: boolean;
  diff: PolicyManifestDiff;
  summary: {
    created: number;
    updated: number;
    unchanged: number;
    pruned: number;
    orphans: number;
  };
}

export function draftToManifestSpec(
  input: CreatePolicyInput,
): PolicyManifestSpec {
  const priority =
    typeof input.priority === "number" && Number.isFinite(input.priority)
      ? Math.trunc(input.priority)
      : 100;
  return {
    name: input.name.trim() || "draft-policy",
    policy_type: input.policyType || "ai_guardrail",
    enforcement: input.enforcement || "enforce",
    scope_type: input.scopeType || "organization",
    priority,
    enabled: input.enabled ?? true,
    config:
      input.config &&
      typeof input.config === "object" &&
      !Array.isArray(input.config)
        ? (input.config as Record<string, unknown>)
        : {},
    description: input.description ?? "",
  };
}

export function buildDraftManifest(input: CreatePolicyInput): PolicyManifest {
  return {
    version: "1",
    policies: [draftToManifestSpec(input)],
  };
}

function yamlScalar(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "boolean" || typeof value === "number") {
    return String(value);
  }
  const str = String(value);
  if (
    str === "" ||
    /^[\s]|[\s]$/.test(str) ||
    /[:#[\]{},&*?|>!%@`'"\n\r]/.test(str) ||
    /^(true|false|null|yes|no|on|off|\d+(\.\d+)?)$/i.test(str)
  ) {
    return JSON.stringify(str);
  }
  return str;
}

function serializeYamlValue(value: unknown, indent: number): string {
  const pad = " ".repeat(indent);
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    return value
      .map((item) => {
        if (item !== null && typeof item === "object") {
          const nested = serializeYamlValue(item, indent + 2);
          const lines = nested.split("\n");
          return `${pad}- ${lines[0].trimStart()}\n${lines.slice(1).join("\n")}`.trimEnd();
        }
        return `${pad}- ${yamlScalar(item)}`;
      })
      .join("\n");
  }
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>).sort(
      ([a], [b]) => a.localeCompare(b),
    );
    if (entries.length === 0) return "{}";
    return entries
      .map(([k, v]) => {
        if (v !== null && typeof v === "object") {
          const isEmptyArr = Array.isArray(v) && v.length === 0;
          const isEmptyObj = !Array.isArray(v) && Object.keys(v).length === 0;
          if (isEmptyArr) return `${pad}${k}: []`;
          if (isEmptyObj) return `${pad}${k}: {}`;
          return `${pad}${k}:\n${serializeYamlValue(v, indent + 2)}`;
        }
        return `${pad}${k}: ${yamlScalar(v)}`;
      })
      .join("\n");
  }
  return `${pad}${yamlScalar(value)}`;
}

export function renderManifestYamlPreview(manifest: PolicyManifest): string {
  return `${serializeYamlValue(manifest, 0)}\n`;
}

async function parseErrorMessage(
  response: Response,
  fallback: string,
): Promise<string> {
  try {
    const body = (await response.json()) as { error?: string; detail?: string };
    return body.error || body.detail || fallback;
  } catch {
    return fallback;
  }
}

export async function exportPolicyManifest(
  format: "json" | "yaml" = "yaml",
  signal?: AbortSignal,
): Promise<string> {
  const response = await authenticatedFetch(
    `${API_URL}/policies/manifest?format=${format}`,
    {
      cache: "no-store",
      signal,
      headers: {
        Accept:
          format === "yaml"
            ? "application/x-yaml, text/plain"
            : "application/json",
      },
    },
  );
  if (!response.ok) {
    throw new Error(
      await parseErrorMessage(
        response,
        "Policy manifest could not be exported.",
      ),
    );
  }
  if (format === "yaml") {
    return await response.text();
  }
  const data = await response.json();
  return JSON.stringify(data, null, 2);
}

export async function diffPolicyManifest(
  manifest: PolicyManifest | string,
  signal?: AbortSignal,
): Promise<PolicyManifestDiffResponse> {
  const body =
    typeof manifest === "string" ? { manifest_yaml: manifest } : { manifest };
  const response = await authenticatedFetch(
    `${API_URL}/policies/manifest/diff`,
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    },
  );
  if (!response.ok) {
    throw new Error(
      await parseErrorMessage(response, "Policy GitOps diff failed."),
    );
  }
  return (await response.json()) as PolicyManifestDiffResponse;
}

export async function simulatePolicyManifest(
  manifest: PolicyManifest | string,
  scenarios: PolicySimulationScenario[],
  signal?: AbortSignal,
): Promise<PolicyManifestSimulateResponse> {
  const body =
    typeof manifest === "string"
      ? { manifest_yaml: manifest, scenarios }
      : { manifest, scenarios };
  const response = await authenticatedFetch(
    `${API_URL}/policies/manifest/simulate`,
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    },
  );
  if (!response.ok) {
    throw new Error(
      await parseErrorMessage(response, "Shadow policy simulation failed."),
    );
  }
  return (await response.json()) as PolicyManifestSimulateResponse;
}

export async function applyPolicyManifest(
  manifest: PolicyManifest | string,
  options: { dryRun?: boolean; prune?: boolean } = {},
  signal?: AbortSignal,
): Promise<PolicyManifestApplyResponse> {
  const body = {
    ...(typeof manifest === "string"
      ? { manifest_yaml: manifest }
      : { manifest }),
    dry_run: options.dryRun ?? true,
    prune: options.prune ?? false,
  };
  const response = await authenticatedFetch(
    `${API_URL}/policies/manifest/apply`,
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    },
  );
  if (!response.ok) {
    throw new Error(
      await parseErrorMessage(response, "Policy manifest apply failed."),
    );
  }
  return (await response.json()) as PolicyManifestApplyResponse;
}
