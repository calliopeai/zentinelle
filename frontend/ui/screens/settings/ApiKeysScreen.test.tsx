import type { LinkProps } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import { UiEnvironment } from "@/components/UiEnvironment";
import en from "@/messages/en.json";

import { ApiKeysScreen } from "./ApiKeysScreen";

function TestLink({ ref, href, children, ...props }: LinkProps) {
  return (
    <a ref={ref} href={href} {...props}>
      {children}
    </a>
  );
}

describe("ApiKeysScreen hardening controls", () => {
  it("displays rate limit, IP allowlist, and rotation grace window", () => {
    render(
      <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
        <UiEnvironment link={TestLink}>
          <ApiKeysScreen
            keys={{
              data: [
                {
                  id: "k-1",
                  name: "hardened-sync",
                  keyPrefix: "znt_k1",
                  status: "active",
                  scopes: ["read", "write"],
                  rateLimit: 600,
                  allowedIps: ["10.0.0.0/8", "203.0.113.5"],
                  graceExpiresAt: "2099-01-01T00:00:00Z",
                  createdAt: "2026-10-01T00:00:00Z",
                },
              ],
            }}
            search=""
            onSearchChange={vi.fn()}
            onCreate={vi.fn(async () => {})}
            onRevoke={vi.fn(async () => {})}
            onDelete={vi.fn(async () => {})}
          />
        </UiEnvironment>
      </NextIntlClientProvider>,
    );

    expect(screen.getByText("600 req/min")).toBeInTheDocument();
    expect(screen.getByText("10.0.0.0/8, 203.0.113.5")).toBeInTheDocument();
    expect(screen.getByText(/Grace until/i)).toBeInTheDocument();
  });

  it("submits optional rate limit and IP allowlist from CreateApiKeyDialog", async () => {
    const user = userEvent.setup();
    const onCreate = vi.fn(async () => {});
    render(
      <NextIntlClientProvider locale="en" messages={en} timeZone="UTC">
        <UiEnvironment link={TestLink}>
          <ApiKeysScreen
            keys={{ data: [] }}
            search=""
            onSearchChange={vi.fn()}
            onCreate={onCreate}
            onRevoke={vi.fn(async () => {})}
            onDelete={vi.fn(async () => {})}
          />
        </UiEnvironment>
      </NextIntlClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: "New API key" }));
    await user.type(screen.getByLabelText("Name"), "ci-hardened");
    await user.type(screen.getByLabelText("Rate limit (req/min)"), "300");
    await user.type(
      screen.getByLabelText("IP allowlist (CIDR / IP)"),
      "10.0.0.0/8, 198.51.100.7",
    );
    await user.click(screen.getByRole("button", { name: "Create key" }));

    expect(onCreate).toHaveBeenCalledWith({
      name: "ci-hardened",
      scopes: ["read"],
      rateLimit: 300,
      allowedIps: ["10.0.0.0/8", "198.51.100.7"],
    });
  });
});
