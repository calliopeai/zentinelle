import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import type {
  CycloneDxAiBom,
  GdprDsarBundle,
  WormAuditCheckpoint,
} from "@/lib/ai-bom-assurance";
import { ROLE_CAPABILITIES } from "@/ui/product";
import { ShellStory } from "../../storybook/ShellStory";
import { AiBomAssuranceScreen } from "./AiBomAssuranceScreen";

const SAMPLE_BOM: CycloneDxAiBom = {
  bomFormat: "CycloneDX",
  specVersion: "1.6",
  serialNumber: "urn:uuid:8f14e45f-ceea-467a-9b2a-1234567890ab",
  version: 1,
  metadata: {
    timestamp: "2026-12-30T18:00:00Z",
    component: {
      type: "application",
      "bom-ref": "tenant:acme-prod",
      name: "zentinelle-ai-fleet-acme-prod",
    },
  },
  components: [
    {
      type: "machine-learning-model",
      "bom-ref": "model:anthropic:claude-sonnet-4-5",
      name: "claude-sonnet-4-5",
      supplier: { name: "anthropic" },
      properties: [
        { name: "zentinelle:kind", value: "llm_model" },
        { name: "zentinelle:cost_usd_window", value: "412.500000" },
      ],
    },
    {
      type: "application",
      "bom-ref": "agent:research-agent",
      name: "Research Assistant",
      version: "2.4.1",
      properties: [
        { name: "zentinelle:kind", value: "agent_endpoint" },
        { name: "zentinelle:agent_type", value: "claude_code" },
        {
          name: "zentinelle:image_digest",
          value: "sha256:abcdef1234567890abcdef1234567890",
        },
      ],
      externalReferences: [
        {
          type: "bom",
          url: "https://registry.acme.example/sbom/research-agent.spdx.json",
          comment: "OCI SBOM (SPDX)",
        },
      ],
    },
    {
      type: "application",
      "bom-ref": "agent:github-mcp",
      name: "GitHub MCP Server",
      version: "1.2.0",
      properties: [
        { name: "zentinelle:kind", value: "agent_endpoint" },
        { name: "zentinelle:agent_type", value: "mcp" },
      ],
    },
    {
      type: "service",
      "bom-ref": "policy:pol-pii-1",
      name: "PII Redaction Guard",
      properties: [
        { name: "zentinelle:kind", value: "governance_policy" },
        { name: "zentinelle:enforcement", value: "enforce" },
      ],
    },
  ],
};

const SAMPLE_CHECKPOINT: WormAuditCheckpoint = {
  schema: "zentinelle.worm.checkpoint.v1",
  tenant_id: "acme-prod",
  window_days: 30,
  source: "audit_log",
  genesis_hash: "0".repeat(64),
  head_hash: "a".repeat(64),
  entry_count: 1420,
  first_entry_hash: "b".repeat(64),
  last_entry_hash: "a".repeat(64),
  chain_valid: true,
  generated_at: "2026-12-30T18:05:00Z",
  algorithm: "HMAC-SHA256",
  signature: "c".repeat(64),
};

const SAMPLE_DSAR: GdprDsarBundle = {
  schema: "zentinelle.gdpr.dsar.v1",
  tenant_id: "acme-prod",
  subject_id: "alice@acme.example",
  generated_at: "2026-12-30T18:10:00Z",
  counts: { events: 18, usage_metrics: 42, audit_logs: 4, total: 64 },
  records: { events: [], usage_metrics: [], audit_logs: [] },
};

const meta = {
  title: "Risk & compliance/Screens/AI-BOM & Assurance",
  component: AiBomAssuranceScreen,
  parameters: { layout: "fullscreen" },
  args: {
    capabilities: ROLE_CAPABILITIES.admin,
    windowDays: 30,
    onWindowDaysChange: fn(),
    bom: SAMPLE_BOM,
    checkpoint: SAMPLE_CHECKPOINT,
    checkpointHistory: [SAMPLE_CHECKPOINT],
    onRefreshBom: fn(),
    onDownloadBom: fn(),
    onVerifyCheckpoint: fn(async () => undefined),
    onExportDsar: fn(async () => SAMPLE_DSAR),
    onDownloadDsar: fn(),
  },
  render: (args) => (
    <ShellStory path="/compliance/ai-bom" defaultAssistantHidden>
      <AiBomAssuranceScreen {...args} />
    </ShellStory>
  ),
} satisfies Meta<typeof AiBomAssuranceScreen>;

export default meta;
type Story = StoryObj<typeof meta>;

export const AiBomTab: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("heading", { name: "AI-BOM & Cryptographic Assurance" }),
    ).toBeInTheDocument();
    await expect(canvas.getByText("claude-sonnet-4-5")).toBeInTheDocument();
    await expect(canvas.getByText("OCI SBOM (SPDX)")).toBeInTheDocument();
  },
};

export const WormCheckpointTab: Story = {
  args: {
    defaultTab: "worm",
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText("Chain valid & signed")).toBeInTheDocument();
  },
};

export const GdprDsarTab: Story = {
  args: {
    defaultTab: "dsar",
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.type(
      canvas.getByLabelText("Data subject user ID"),
      "alice@acme.example",
    );
    await userEvent.click(
      canvas.getByRole("button", { name: "Generate DSAR bundle" }),
    );
    await expect(
      await canvas.findByRole("button", { name: "Download DSAR JSON" }),
    ).toBeInTheDocument();
  },
};

export const ViewerDsarRestricted: Story = {
  args: {
    capabilities: ROLE_CAPABILITIES.viewer,
    defaultTab: "dsar",
  },
};
