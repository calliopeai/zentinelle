import type { EndpointData } from "@/graphql/agents/types";

export interface McpToolAnnotations {
  readOnlyHint?: boolean;
  destructiveHint?: boolean;
  idempotentHint?: boolean;
  openWorldHint?: boolean;
}

export interface McpToolDescriptor {
  name: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
  annotations?: McpToolAnnotations;
}

export type McpDriftStatus = "pinned" | "drift" | "unpinned";

export interface McpServerRecord {
  id: string;
  agentId: string;
  name: string;
  description?: string;
  status: string;
  health: string;
  upstreamUrl: string;
  pinnedDigest: string | null;
  observedDigest: string | null;
  strictDigestPin: boolean;
  driftStatus: McpDriftStatus;
  lastPinnedAt: string | null;
  lastHeartbeat: string | null;
  tools: McpToolDescriptor[];
  rawMetadata: Record<string, unknown>;
}

export interface McpManifestVerificationResult {
  valid: boolean;
  digest: string;
  toolCount: number;
  tools: McpToolDescriptor[];
  matchesPin: boolean | null;
  error?: string;
}

/**
 * Recursively canonicalize a JSON value by sorting object keys
 * lexicographically, matching Go's `encoding/json.Marshal` in `gateway/mcp.go`.
 */
export function canonicalizeJsonValue(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalizeJsonValue(item)).join(",")}]`;
  }
  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  const entries = keys
    .filter((key) => obj[key] !== undefined)
    .map((key) => `${JSON.stringify(key)}:${canonicalizeJsonValue(obj[key])}`);
  return `{${entries.join(",")}}`;
}

/**
 * Pure-JS SHA-256 fallback for environments where `crypto.subtle` is absent.
 */
function sha256Fallback(message: string): string {
  const bytes = new TextEncoder().encode(message);
  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);
  const H = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c,
    0x1f83d9ab, 0x5be0cd19,
  ]);
  const bitLen = bytes.length * 8;
  const paddedLen = Math.ceil((bytes.length + 9) / 64) * 64;
  const padded = new Uint8Array(paddedLen);
  padded.set(bytes);
  padded[bytes.length] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(paddedLen - 4, bitLen >>> 0, false);

  const W = new Uint32Array(64);
  const rotr = (x: number, n: number) => (x >>> n) | (x << (32 - n));

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i++) {
      W[i] = view.getUint32(offset + i * 4, false);
    }
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(W[i - 15], 7) ^ rotr(W[i - 15], 18) ^ (W[i - 15] >>> 3);
      const s1 = rotr(W[i - 2], 17) ^ rotr(W[i - 2], 19) ^ (W[i - 2] >>> 10);
      W[i] = (W[i - 16] + s0 + W[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + K[i] + W[i]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }
    H[0] = (H[0] + a) >>> 0;
    H[1] = (H[1] + b) >>> 0;
    H[2] = (H[2] + c) >>> 0;
    H[3] = (H[3] + d) >>> 0;
    H[4] = (H[4] + e) >>> 0;
    H[5] = (H[5] + f) >>> 0;
    H[6] = (H[6] + g) >>> 0;
    H[7] = (H[7] + h) >>> 0;
  }
  return Array.from(H)
    .map((word) => word.toString(16).padStart(8, "0"))
    .join("");
}

/**
 * Compute the deterministic SHA-256 hex digest of an MCP `tools/list` array,
 * matching `computeMCPToolsManifestDigest` in `gateway/mcp.go`.
 */
export async function computeMcpToolsDigest(
  tools: readonly unknown[],
): Promise<string> {
  const canonicalItems = tools.map((tool) => canonicalizeJsonValue(tool));
  canonicalItems.sort();
  const payload = `[${canonicalItems.join(",")}]`;

  if (typeof globalThis.crypto?.subtle?.digest === "function") {
    const encoded = new TextEncoder().encode(payload);
    const hashBuffer = await globalThis.crypto.subtle.digest(
      "SHA-256",
      encoded,
    );
    return Array.from(new Uint8Array(hashBuffer))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }
  return sha256Fallback(payload);
}

/**
 * Parse a `tools/list` JSON-RPC 2.0 envelope (or bare `{ tools: [...] }` / `[...]` array),
 * compute its canonical SHA-256 digest, and compare against an optional pinned digest.
 */
export async function verifyMcpManifestJson(
  rawJson: string,
  pinnedDigest: string | null,
): Promise<McpManifestVerificationResult> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    return {
      valid: false,
      digest: "",
      toolCount: 0,
      tools: [],
      matchesPin: null,
      error:
        "Invalid JSON payload. Paste a tools/list response or tools array.",
    };
  }

  let rawTools: unknown = null;
  if (Array.isArray(parsed)) {
    rawTools = parsed;
  } else if (parsed && typeof parsed === "object") {
    const obj = parsed as Record<string, unknown>;
    if (
      obj.result &&
      typeof obj.result === "object" &&
      Array.isArray((obj.result as Record<string, unknown>).tools)
    ) {
      rawTools = (obj.result as Record<string, unknown>).tools;
    } else if (Array.isArray(obj.tools)) {
      rawTools = obj.tools;
    }
  }

  if (!Array.isArray(rawTools)) {
    return {
      valid: false,
      digest: "",
      toolCount: 0,
      tools: [],
      matchesPin: null,
      error:
        "Expected a JSON-RPC 2.0 tools/list response with result.tools or a tools array.",
    };
  }

  const tools: McpToolDescriptor[] = rawTools
    .filter((item): item is Record<string, unknown> =>
      Boolean(item && typeof item === "object"),
    )
    .map((item) => {
      const ann =
        item.annotations && typeof item.annotations === "object"
          ? (item.annotations as Record<string, unknown>)
          : undefined;
      return {
        name: typeof item.name === "string" ? item.name : "unnamed_tool",
        description:
          typeof item.description === "string" ? item.description : undefined,
        inputSchema:
          item.inputSchema && typeof item.inputSchema === "object"
            ? (item.inputSchema as Record<string, unknown>)
            : undefined,
        annotations: ann
          ? {
              readOnlyHint: Boolean(ann.readOnlyHint),
              destructiveHint: Boolean(ann.destructiveHint),
              idempotentHint: Boolean(ann.idempotentHint),
              openWorldHint: Boolean(ann.openWorldHint),
            }
          : undefined,
      };
    });

  const digest = await computeMcpToolsDigest(rawTools);
  const matchesPin = pinnedDigest ? digest === pinnedDigest : null;

  return {
    valid: true,
    digest,
    toolCount: tools.length,
    tools,
    matchesPin,
  };
}

function readString(
  meta: Record<string, unknown>,
  keys: readonly string[],
): string | null {
  for (const key of keys) {
    const val = meta[key];
    if (typeof val === "string" && val.trim()) {
      return val.trim();
    }
  }
  return null;
}

function extractTools(meta: Record<string, unknown>): McpToolDescriptor[] {
  const raw = meta.tools ?? meta.mcp_tools;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((item): item is Record<string, unknown> =>
      Boolean(item && typeof item === "object"),
    )
    .map((item) => {
      const ann =
        item.annotations && typeof item.annotations === "object"
          ? (item.annotations as Record<string, unknown>)
          : undefined;
      return {
        name: typeof item.name === "string" ? item.name : "unnamed_tool",
        description:
          typeof item.description === "string" ? item.description : undefined,
        inputSchema:
          item.inputSchema && typeof item.inputSchema === "object"
            ? (item.inputSchema as Record<string, unknown>)
            : undefined,
        annotations: ann
          ? {
              readOnlyHint: Boolean(ann.readOnlyHint),
              destructiveHint: Boolean(ann.destructiveHint),
              idempotentHint: Boolean(ann.idempotentHint),
              openWorldHint: Boolean(ann.openWorldHint),
            }
          : undefined,
      };
    });
}

export function deriveDriftStatus(
  pinnedDigest: string | null,
  observedDigest: string | null,
): McpDriftStatus {
  if (!pinnedDigest) return "unpinned";
  if (observedDigest && observedDigest !== pinnedDigest) return "drift";
  return "pinned";
}

/**
 * Convert a GraphQL `AgentEndpoint` (with `agentType === "mcp"`) into an
 * `McpServerRecord` for the MCP Registry & Manifest Digest Pinning screen.
 */
export function endpointToMcpServer(endpoint: EndpointData): McpServerRecord {
  const meta =
    endpoint.metadata && typeof endpoint.metadata === "object"
      ? (endpoint.metadata as Record<string, unknown>)
      : {};
  const pinnedDigest = readString(meta, [
    "pinned_manifest_digest",
    "manifest_digest",
    "tools_digest",
  ]);
  const observedDigest =
    readString(meta, [
      "observed_manifest_digest",
      "current_manifest_digest",
      "last_observed_digest",
    ]) ?? pinnedDigest;
  const upstreamUrl =
    readString(meta, [
      "upstream_url",
      "mcp_upstream_url",
      "endpoint_url",
      "url",
    ]) ?? `/mcp/${endpoint.agentId}`;
  const strictDigestPin = Boolean(
    meta.strict_digest_pin ?? meta.mcp_strict_digest_pin ?? false,
  );
  const lastPinnedAt = readString(meta, [
    "last_pinned_at",
    "manifest_pinned_at",
  ]);

  return {
    id: endpoint.id,
    agentId: endpoint.agentId,
    name: endpoint.name,
    description: endpoint.description,
    status: endpoint.status,
    health: endpoint.health,
    upstreamUrl,
    pinnedDigest,
    observedDigest,
    strictDigestPin,
    driftStatus: deriveDriftStatus(pinnedDigest, observedDigest),
    lastPinnedAt,
    lastHeartbeat: endpoint.lastHeartbeat ?? null,
    tools: extractTools(meta),
    rawMetadata: meta,
  };
}
