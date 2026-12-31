import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import en from "@/messages/en.json";

import {
  IdentitySettingsScreen,
  type IdentitySettingsScreenProps,
} from "./IdentitySettingsScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

function renderScreen(overrides: Partial<IdentitySettingsScreenProps> = {}) {
  const props: IdentitySettingsScreenProps = {
    tenantId: "acme-prod",
    baseUrl: "https://zentinelle.example.com",
    onMfaEnroll: vi.fn(async (name) => ({
      device_id: "dev-1",
      name,
      secret: "JBSWY3DPEHPK3PXP",
      provisioning_uri:
        "otpauth://totp/Zentinelle:admin?secret=JBSWY3DPEHPK3PXP&issuer=Zentinelle",
      recovery_codes: ["ABCD-1234", "EFGH-5678"],
      active: false,
    })),
    onMfaVerify: vi.fn(async () => ({
      verified: true,
      active: true,
      method: "totp" as const,
      device_id: "dev-1",
    })),
    onMfaDisable: vi.fn(async () => ({ disabled: true })),
    onMintEnrollmentToken: vi.fn(async (input) => ({
      id: "enr-1",
      tenant_id: "acme-prod",
      token: "znt_enr_secret_token_once",
      token_prefix: "znt_enr_secr",
      max_uses: input.max_uses,
      allowed_agent_types: input.allowed_agent_types,
      expires_at: "2026-12-30T23:55:00Z",
    })),
    ...overrides,
  };
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
      <UiEnvironment link={TestLink}>
        <IdentitySettingsScreen {...props} />
      </UiEnvironment>
    </NextIntlClientProvider>,
  );
  return props;
}

describe("IdentitySettingsScreen", () => {
  it("supports TOTP MFA enroll, verify, and disable flows", async () => {
    const user = userEvent.setup();
    const props = renderScreen();

    await user.click(
      screen.getByRole("button", { name: "Enroll TOTP device" }),
    );
    expect(props.onMfaEnroll).toHaveBeenCalledWith("Authenticator App");
    expect(await screen.findByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();
    expect(screen.getByText("ABCD-1234")).toBeInTheDocument();

    await user.type(screen.getByLabelText("6-digit TOTP code"), "654321");
    await user.click(
      screen.getByRole("button", { name: /Verify & activate/i }),
    );
    expect(props.onMfaVerify).toHaveBeenCalledWith({
      device_id: "dev-1",
      code: "654321",
    });
    expect(
      await screen.findByText(/TOTP MFA is verified and active/i),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Current TOTP code"), "654321");
    await user.click(screen.getByRole("button", { name: "Disable MFA" }));
    expect(props.onMfaDisable).toHaveBeenCalledWith({ code: "654321" });
    expect(
      await screen.findByText(/TOTP MFA has been disabled/i),
    ).toBeInTheDocument();
  });

  it("displays SAML 2.0 metadata/ACS and SCIM 2.0 endpoints", async () => {
    renderScreen({ defaultTab: "sso" });

    expect(
      screen.getByText(
        "https://zentinelle.example.com/api/zentinelle/v1/identity/saml/acme-prod/metadata",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "https://zentinelle.example.com/api/zentinelle/v1/identity/saml/acme-prod/acs",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "https://zentinelle.example.com/api/zentinelle/v1/scim/v2/Users",
      ),
    ).toBeInTheDocument();
  });

  it("mints short-lived enrollment tokens and shows workload attestation examples", async () => {
    const user = userEvent.setup();
    const props = renderScreen({ defaultTab: "workload" });

    await user.type(screen.getByLabelText("Label"), "prod-k8s");
    await user.type(
      screen.getByLabelText("Allowed agent types"),
      "langgraph, crewai",
    );
    await user.click(
      screen.getByRole("button", { name: "Mint enrollment token" }),
    );

    expect(props.onMintEnrollmentToken).toHaveBeenCalledWith({
      label: "prod-k8s",
      ttl_minutes: 15,
      max_uses: 1,
      allowed_agent_types: ["langgraph", "crewai"],
    });
    expect(
      await screen.findByText("znt_enr_secret_token_once"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "https://zentinelle.example.com/api/zentinelle/v1/identity/attest",
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/k8s_sa/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/spiffe_jwt/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/aws_sts/).length).toBeGreaterThanOrEqual(1);
  });
});
