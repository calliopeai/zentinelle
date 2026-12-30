import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import { ShellStory } from "../../storybook/ShellStory";
import { IdentitySettingsScreen } from "./IdentitySettingsScreen";

const callbacks = {
  onMfaEnroll: fn(async (name: string) => ({
    device_id: "dev-7f3c",
    name,
    secret: "JBSWY3DPEHPK3PXP",
    provisioning_uri:
      "otpauth://totp/Zentinelle:leo@calliope.ai?secret=JBSWY3DPEHPK3PXP&issuer=Zentinelle",
    recovery_codes: [
      "ABCD-1234",
      "EFGH-5678",
      "IJKL-9012",
      "MNOP-3456",
      "QRST-7890",
      "UVWX-1122",
      "YZAB-3344",
      "CDEF-5566",
    ],
    active: false,
  })),
  onMfaVerify: fn(async () => ({
    verified: true,
    active: true,
    method: "totp" as const,
    device_id: "dev-7f3c",
  })),
  onMfaDisable: fn(async () => ({
    disabled: true,
  })),
  onMintEnrollmentToken: fn(async (input) => ({
    id: "enr-1a2b",
    tenant_id: "acme-prod",
    token: "znt_enr_live_9f8e7d6c5b4a3210",
    token_prefix: "znt_enr_live",
    max_uses: input.max_uses,
    allowed_agent_types: input.allowed_agent_types,
    expires_at: "2026-12-30T23:55:00Z",
    role: "zentinelle_admin",
  })),
};

const meta = {
  title: "Settings/Screens/Identity & Access",
  component: IdentitySettingsScreen,
  parameters: { layout: "fullscreen" },
  args: {
    tenantId: "acme-prod",
    baseUrl: "https://zentinelle.example.com",
    ...callbacks,
  },
  render: (args) => (
    <ShellStory path="/settings/identity" defaultAssistantHidden>
      <IdentitySettingsScreen {...args} />
    </ShellStory>
  ),
} satisfies Meta<typeof IdentitySettingsScreen>;
export default meta;

type Story = StoryObj<typeof meta>;

export const MfaTab: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("heading", { name: "Identity & Access" }),
    ).toBeInTheDocument();
    await userEvent.click(
      canvas.getByRole("button", { name: "Enroll TOTP device" }),
    );
    await expect(
      await canvas.findByText(/JBSWY3DPEHPK3PXP/),
    ).toBeInTheDocument();
  },
};

export const SamlAndScimTab: Story = {
  args: {
    defaultTab: "sso",
  },
};

export const WorkloadAttestationTab: Story = {
  args: {
    defaultTab: "workload",
  },
};
