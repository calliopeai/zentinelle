import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import type {
  CycloneDxAiBom,
  GdprDsarBundle,
  WormAuditCheckpoint,
} from "@/lib/ai-bom-assurance";
import en from "@/messages/en.json";
import { ROLE_CAPABILITIES } from "@/ui/product";

import {
  AiBomAssuranceScreen,
  type AiBomAssuranceScreenProps,
} from "./AiBomAssuranceScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

const BOM: CycloneDxAiBom = {
  bomFormat: "CycloneDX",
  specVersion: "1.6",
  serialNumber: "urn:uuid:11111111-2222-3333-4444-555555555555",
  version: 1,
  metadata: {
    timestamp: "2026-12-30T18:00:00Z",
    component: {
      type: "application",
      "bom-ref": "tenant:acme",
      name: "zentinelle-ai-fleet-acme",
    },
  },
  components: [
    {
      type: "machine-learning-model",
      "bom-ref": "model:openai:gpt-5",
      name: "gpt-5",
      supplier: { name: "openai" },
      properties: [
        { name: "zentinelle:kind", value: "llm_model" },
        { name: "zentinelle:cost_usd_window", value: "120.000000" },
      ],
    },
    {
      type: "application",
      "bom-ref": "agent:mcp-github",
      name: "GitHub MCP",
      version: "1.0.0",
      properties: [
        { name: "zentinelle:kind", value: "agent_endpoint" },
        { name: "zentinelle:agent_type", value: "mcp" },
      ],
      externalReferences: [
        {
          type: "bom",
          url: "https://oci.acme.example/sbom/mcp-github.cdx.json",
          comment: "OCI SBOM (CycloneDX)",
        },
      ],
    },
  ],
};

const CHECKPOINT: WormAuditCheckpoint = {
  schema: "zentinelle.worm.checkpoint.v1",
  tenant_id: "acme",
  window_days: 30,
  source: "audit_log",
  genesis_hash: "0".repeat(64),
  head_hash: "f".repeat(64),
  entry_count: 512,
  first_entry_hash: "e".repeat(64),
  last_entry_hash: "f".repeat(64),
  chain_valid: true,
  generated_at: "2026-12-30T18:05:00Z",
  algorithm: "HMAC-SHA256",
  signature: "d".repeat(64),
};

const DSAR: GdprDsarBundle = {
  schema: "zentinelle.gdpr.dsar.v1",
  tenant_id: "acme",
  subject_id: "alice@acme.example",
  generated_at: "2026-12-30T18:10:00Z",
  counts: { events: 5, usage_metrics: 12, audit_logs: 2, total: 19 },
  records: { events: [], usage_metrics: [], audit_logs: [] },
};

function renderScreen(overrides: Partial<AiBomAssuranceScreenProps> = {}) {
  const props: AiBomAssuranceScreenProps = {
    capabilities: ROLE_CAPABILITIES.auditor,
    windowDays: 30,
    onWindowDaysChange: vi.fn(),
    bom: BOM,
    checkpoint: CHECKPOINT,
    checkpointHistory: [CHECKPOINT],
    onRefreshBom: vi.fn(),
    onDownloadBom: vi.fn(),
    onVerifyCheckpoint: vi.fn(async () => undefined),
    onExportDsar: vi.fn(async () => DSAR),
    onDownloadDsar: vi.fn(),
    ...overrides,
  };
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <AiBomAssuranceScreen {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
  return props;
}

describe("AiBomAssuranceScreen", () => {
  it("renders CycloneDX 1.6 AI-BOM components, OCI SBOM references, and 1-click download", async () => {
    const user = userEvent.setup();
    const props = renderScreen();

    expect(screen.getByText("CycloneDX 1.6")).toBeInTheDocument();
    expect(screen.getByText("gpt-5")).toBeInTheDocument();
    expect(screen.getByText("GitHub MCP")).toBeInTheDocument();
    expect(screen.getByText("OCI SBOM (CycloneDX)")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Download CycloneDX 1.6 JSON" }),
    );
    expect(props.onDownloadBom).toHaveBeenCalledTimes(1);
  });

  it("verifies WORM audit checkpoints and shows anchor history", async () => {
    const user = userEvent.setup();
    const props = renderScreen({ defaultTab: "worm" });

    expect(screen.getByText("Chain valid & signed")).toBeInTheDocument();
    expect(screen.getAllByText("512")).toHaveLength(2);

    await user.click(
      screen.getByRole("button", { name: "Verify fresh checkpoint" }),
    );
    expect(props.onVerifyCheckpoint).toHaveBeenCalledTimes(1);
  });

  it("allows auditors to trigger GDPR DSAR export and download JSON", async () => {
    const user = userEvent.setup();
    const props = renderScreen({ defaultTab: "dsar" });

    await user.type(
      screen.getByLabelText("Data subject user ID"),
      "alice@acme.example",
    );
    await user.click(
      screen.getByRole("button", { name: "Generate DSAR bundle" }),
    );

    expect(props.onExportDsar).toHaveBeenCalledWith("alice@acme.example");
    const downloadBtn = await screen.findByRole("button", {
      name: "Download DSAR JSON",
    });
    await user.click(downloadBtn);
    expect(props.onDownloadDsar).toHaveBeenCalledWith(
      "alice@acme.example",
      DSAR,
    );
  });

  it("blocks GDPR DSAR export for viewer role without canExportAuditLogs", () => {
    renderScreen({
      capabilities: ROLE_CAPABILITIES.viewer,
      defaultTab: "dsar",
    });

    expect(
      screen.getByText("Audit export permission required"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Generate DSAR bundle" }),
    ).not.toBeInTheDocument();
  });
});
