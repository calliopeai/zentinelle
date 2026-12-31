import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import {
  computeMcpToolsDigest,
  type McpServerRecord,
} from "@/lib/mcp-registry";
import en from "@/messages/en.json";

import {
  McpRegistryScreen,
  type McpRegistryScreenProps,
} from "./McpRegistryScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

const SERVERS: McpServerRecord[] = [
  {
    id: "mcp-1",
    agentId: "github-mcp",
    name: "GitHub MCP",
    status: "active",
    health: "healthy",
    upstreamUrl: "https://mcp.github.internal/mcp",
    pinnedDigest:
      "a3f1c8d9e2b4567890abcdef1234567890abcdef1234567890abcdef12345678",
    observedDigest:
      "a3f1c8d9e2b4567890abcdef1234567890abcdef1234567890abcdef12345678",
    strictDigestPin: true,
    driftStatus: "pinned",
    lastPinnedAt: "2026-12-30T14:00:00Z",
    lastHeartbeat: "2026-12-30T18:10:00Z",
    tools: [
      {
        name: "list_pull_requests",
        description: "List PRs",
        annotations: { readOnlyHint: true },
      },
      {
        name: "delete_branch",
        description: "Delete a branch",
        annotations: { destructiveHint: true, openWorldHint: true },
      },
    ],
    rawMetadata: {},
  },
  {
    id: "mcp-2",
    agentId: "postgres-mcp",
    name: "Postgres MCP",
    status: "active",
    health: "degraded",
    upstreamUrl: "http://pg-mcp.svc:8080/mcp",
    pinnedDigest: "1".repeat(64),
    observedDigest: "9".repeat(64),
    strictDigestPin: false,
    driftStatus: "drift",
    lastPinnedAt: "2026-12-28T09:00:00Z",
    lastHeartbeat: "2026-12-30T18:12:00Z",
    tools: [
      {
        name: "drop_table",
        description: "Drop SQL table",
        annotations: { destructiveHint: true },
      },
    ],
    rawMetadata: {},
  },
];

function renderScreen(overrides: Partial<McpRegistryScreenProps> = {}) {
  const props: McpRegistryScreenProps = {
    servers: SERVERS,
    canMutate: true,
    onPinManifest: vi.fn(async () => undefined),
    onToggleStrictPin: vi.fn(async () => undefined),
    ...overrides,
  };
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <McpRegistryScreen {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
  return props;
}

describe("McpRegistryScreen", () => {
  it("renders registered MCP servers, drift badges, and tool annotations", () => {
    renderScreen();

    expect(
      screen.getByRole("heading", { name: "MCP Server Registry" }),
    ).toBeInTheDocument();
    expect(screen.getByText("GitHub MCP")).toBeInTheDocument();
    expect(screen.getByText("Postgres MCP")).toBeInTheDocument();
    expect(screen.getByText("list_pull_requests")).toBeInTheDocument();
    expect(screen.getByText("delete_branch")).toBeInTheDocument();
    expect(screen.getByText("Read-only")).toBeInTheDocument();
    expect(screen.getByText("Destructive")).toBeInTheDocument();
    expect(screen.getByText("Open-world")).toBeInTheDocument();
  });

  it("verifies a pasted tools/list manifest and allows pinning the computed SHA-256 digest", async () => {
    const user = userEvent.setup();
    const props = renderScreen();

    const payload = JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      result: {
        tools: [
          {
            name: "read_repo",
            description: "Read files",
            annotations: { readOnlyHint: true },
          },
        ],
      },
    });
    const expectedDigest = await computeMcpToolsDigest([
      {
        name: "read_repo",
        description: "Read files",
        annotations: { readOnlyHint: true },
      },
    ]);

    const textarea = screen.getByLabelText("tools/list JSON payload");
    await user.click(textarea);
    await user.paste(payload);
    await user.click(
      screen.getByRole("button", { name: /Compute & verify SHA-256/i }),
    );

    expect(await screen.findByText(expectedDigest)).toBeInTheDocument();
    expect(screen.getByText("Digest mismatch (drift)")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Pin computed digest" }),
    );
    expect(props.onPinManifest).toHaveBeenCalledWith(
      SERVERS[0],
      expectedDigest,
      [
        expect.objectContaining({
          name: "read_repo",
          annotations: expect.objectContaining({ readOnlyHint: true }),
        }),
      ],
    );
  });

  it("computes deterministic order-independent SHA-256 digests matching gateway/mcp.go", async () => {
    const d1 = await computeMcpToolsDigest([
      { b: 2, a: 1, name: "zeta" },
      { name: "alpha", x: true },
    ]);
    const d2 = await computeMcpToolsDigest([
      { x: true, name: "alpha" },
      { name: "zeta", a: 1, b: 2 },
    ]);
    expect(d1).toHaveLength(64);
    expect(d1).toBe(d2);
  });

  it("allows re-pinning drifted server and toggling strict digest enforcement", async () => {
    const user = userEvent.setup();
    const props = renderScreen();

    await user.click(screen.getByRole("button", { name: "Postgres MCP" }));
    await user.click(
      screen.getByRole("button", {
        name: /Approve & re-pin observed digest/i,
      }),
    );
    expect(props.onPinManifest).toHaveBeenCalledWith(
      SERVERS[1],
      "9".repeat(64),
      SERVERS[1].tools,
    );

    await user.click(
      screen.getByRole("button", { name: /Enable strict pin \(HTTP 403\)/i }),
    );
    expect(props.onToggleStrictPin).toHaveBeenCalledWith(SERVERS[1], true);
  });
});
