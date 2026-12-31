import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import en from "@/messages/en.json";

import {
  TenantSwitcher,
  type TenantMembershipOption,
  type TenantSwitcherProps,
} from "./TenantSwitcher";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

function renderSwitcher(props: TenantSwitcherProps) {
  return render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <TenantSwitcher {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
}

const tenants: TenantMembershipOption[] = [
  { tenant_id: "acme-prod", role: "zentinelle_admin", is_default: true },
  {
    tenant_id: "acme-staging",
    role: "zentinelle_security_policy_author",
    is_default: false,
  },
];

describe("TenantSwitcher", () => {
  it("renders nothing when the user has 0 tenant memberships", () => {
    const { container } = renderSwitcher({
      tenants: [],
      activeTenantId: null,
    });
    expect(container.firstChild).toBeNull();
  });

  it("renders a single-tenant badge when the user has 1 membership", () => {
    renderSwitcher({
      tenants: [tenants[0]],
      activeTenantId: "acme-prod",
    });
    expect(screen.getByTestId("tenant-badge")).toHaveTextContent("acme-prod");
    expect(
      screen.queryByRole("button", { name: /Switch tenant/i }),
    ).not.toBeInTheDocument();
  });

  it("renders a dropdown switcher and invokes onSwitch when >=2 memberships exist", async () => {
    const user = userEvent.setup();
    const onSwitch = vi.fn();
    renderSwitcher({
      tenants,
      activeTenantId: "acme-prod",
      onSwitch,
    });

    const trigger = screen.getByRole("button", {
      name: /Switch tenant \(current: acme-prod\)/i,
    });
    await user.click(trigger);

    expect(screen.getByText("Security Policy Author")).toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: /acme-staging/i }));
    expect(onSwitch).toHaveBeenCalledWith("acme-staging");
  });

  it("disables the switcher while switching", () => {
    renderSwitcher({
      tenants,
      activeTenantId: "acme-prod",
      switching: true,
    });
    expect(
      screen.getByRole("button", { name: /Switch tenant/i }),
    ).toBeDisabled();
  });
});
