import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import { TenantSwitcher, type TenantMembershipOption } from "./TenantSwitcher";

const sampleTenants: TenantMembershipOption[] = [
  {
    tenant_id: "acme-prod",
    role: "zentinelle_admin",
    is_default: true,
  },
  {
    tenant_id: "acme-staging",
    role: "zentinelle_security_policy_author",
    is_default: false,
  },
  {
    tenant_id: "acme-audit",
    role: "zentinelle_auditor",
    is_default: false,
  },
];

const meta = {
  title: "Shell/Tenant switcher",
  component: TenantSwitcher,
  args: {
    tenants: sampleTenants,
    activeTenantId: "acme-prod",
    onSwitch: fn(),
  },
} satisfies Meta<typeof TenantSwitcher>;
export default meta;

type Story = StoryObj<typeof meta>;

export const MultipleTenants: Story = {
  play: async ({ args, canvasElement }) => {
    const canvas = within(canvasElement);
    const body = within(canvasElement.ownerDocument.body);
    await userEvent.click(
      canvas.getByRole("button", { name: /Switch tenant/i }),
    );
    await userEvent.click(
      await body.findByRole("menuitem", { name: /acme-staging/i }),
    );
    await expect(args.onSwitch).toHaveBeenCalledWith("acme-staging");
  },
};

export const SingleTenant: Story = {
  args: {
    tenants: [sampleTenants[0]],
    activeTenantId: "acme-prod",
  },
};

export const Empty: Story = {
  args: {
    tenants: [],
    activeTenantId: null,
  },
};
