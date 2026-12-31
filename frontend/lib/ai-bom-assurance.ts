import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

export interface CycloneDxProperty {
  name: string;
  value: string;
}

export interface CycloneDxExternalReference {
  type: string;
  url: string;
  comment?: string;
}

export interface CycloneDxComponent {
  type: string;
  "bom-ref": string;
  name: string;
  version?: string;
  supplier?: { name: string };
  properties?: CycloneDxProperty[];
  externalReferences?: CycloneDxExternalReference[];
}

export interface CycloneDxAiBom {
  bomFormat: string;
  specVersion: string;
  serialNumber: string;
  version: number;
  metadata: {
    timestamp: string;
    tools?: { components?: CycloneDxComponent[] };
    component?: {
      type: string;
      "bom-ref": string;
      name: string;
      description?: string;
    };
    properties?: CycloneDxProperty[];
  };
  components: CycloneDxComponent[];
  dependencies?: Array<{ ref: string; dependsOn: string[] }>;
}

export interface WormAuditCheckpoint {
  schema: string;
  tenant_id: string;
  window_days: number;
  source: string;
  genesis_hash: string;
  head_hash: string;
  entry_count: number;
  first_entry_hash: string | null;
  last_entry_hash: string | null;
  chain_valid: boolean;
  generated_at: string;
  algorithm: string;
  signature: string;
}

export interface GdprDsarBundle {
  schema: string;
  tenant_id: string;
  subject_id: string;
  generated_at: string;
  counts: {
    events: number;
    usage_metrics: number;
    audit_logs: number;
    total: number;
  };
  records: {
    events: Array<Record<string, unknown>>;
    usage_metrics: Array<Record<string, unknown>>;
    audit_logs: Array<Record<string, unknown>>;
  };
}

async function fetchJson<T>(path: string): Promise<T> {
  const response = await authenticatedFetch(`${API_URL}${path}`, {
    headers: { Accept: "application/json" },
  });
  const body = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;
  if (!response.ok) {
    const message = body.detail ?? body.error ?? `HTTP ${response.status}`;
    throw new Error(typeof message === "string" ? message : "Request failed");
  }
  return body as T;
}

export function fetchAiBom(windowDays = 30): Promise<CycloneDxAiBom> {
  return fetchJson<CycloneDxAiBom>(
    `/compliance/ai-bom?window_days=${encodeURIComponent(String(windowDays))}`,
  );
}

export function aiBomDownloadUrl(windowDays = 30): string {
  return `${API_URL}/compliance/ai-bom?window_days=${encodeURIComponent(String(windowDays))}&download=1`;
}

export function fetchWormCheckpoint(
  windowDays = 30,
): Promise<WormAuditCheckpoint> {
  return fetchJson<WormAuditCheckpoint>(
    `/compliance/worm-checkpoint?window_days=${encodeURIComponent(String(windowDays))}`,
  );
}

export function fetchGdprDsar(userId: string): Promise<GdprDsarBundle> {
  return fetchJson<GdprDsarBundle>(
    `/compliance/dsar?user_id=${encodeURIComponent(userId.trim())}`,
  );
}

export function gdprDsarDownloadUrl(userId: string): string {
  return `${API_URL}/compliance/dsar?user_id=${encodeURIComponent(userId.trim())}&download=1`;
}

export function getComponentProperty(
  component: CycloneDxComponent,
  name: string,
): string {
  return component.properties?.find((prop) => prop.name === name)?.value ?? "";
}

export function triggerJsonDownload(filename: string, payload: unknown): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
