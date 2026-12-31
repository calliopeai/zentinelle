import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import type { McpServerRecord } from "@/lib/mcp-registry";
import { ShellStory } from "../../storybook/ShellStory";
import { McpRegistryScreen } from "./McpRegistryScreen";

const SAMPLE_SERVERS: McpServerRecord[] = [
  {
    id: "mcp-1",
    agentId: "github-mcp",
    name: "GitHub MCP",
    description: "Repository issues, pull requests, and code search.",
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
        description: "List open pull requests in a repository.",
        annotations: { readOnlyHint: true, idempotentHint: true },
      },
      {
        name: "delete_branch",
        description: "Permanently delete a remote Git branch.",
        annotations: { destructiveHint: true, openWorldHint: true },
      },
    ],
    rawMetadata: {},
  },
  {
    id: "mcp-2",
    agentId: "postgres-mcp",
    name: "Postgres Analytics MCP",
    description: "Read-only SQL analytics server.",
    status: "active",
    health: "degraded",
    upstreamUrl: "http://pg-mcp.svc:8080/mcp",
    pinnedDigest:
      "1111111111111111111111111111111111111111111111111111111111111111",
    observedDigest:
      "9999999999999999999999999999999999999999999999999999999999999999",
    strictDigestPin: false,
    driftStatus: "drift",
    lastPinnedAt: "2026-12-28T09:30:00Z",
    lastHeartbeat: "2026-12-30T18:12:00Z",
    tools: [
      {
        name: "run_query",
        description: "Execute SQL query against analytics replica.",
        annotations: { readOnlyHint: true },
      },
      {
        name: "drop_table",
        description: "Injected unexpected destructive tool.",
        annotations: { destructiveHint: true },
      },
    ],
    rawMetadata: {},
  },
];

const meta = {
  title: "Settings/Screens/MCP Server Registry",
  component: McpRegistryScreen,
  parameters: { layout: "fullscreen" },
  args: {
    servers: SAMPLE_SERVERS,
    canMutate: true,
    onRefresh: fn(),
    onPinManifest: fn(async () => undefined),
    onToggleStrictPin: fn(async () => undefined),
  },
  render: (args) => (
    <ShellStory path="/integrations/mcp" defaultAssistantHidden>
      <McpRegistryScreen {...args} />
    </ShellStory>
  ),
} satisfies Meta<typeof McpRegistryScreen>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("heading", { name: "MCP Server Registry" }),
    ).toBeInTheDocument();
    await userEvent.click(
      canvas.getByRole("button", { name: "Postgres Analytics MCP" }),
    );
    await expect(
      canvas.getByRole("button", {
        name: /Approve & re-pin observed digest/i,
      }),
    ).toBeInTheDocument();
  },
};

export const Empty: Story = {
  args: {
    servers: [],
  },
};

export const Loading: Story = {
  args: {
    servers: [],
    loading: true,
  },
};
