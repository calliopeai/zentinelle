import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ROLE_CAPABILITIES, navFor } from "../product";
import { CommandPalette, buildCommandPaletteItems } from "./CommandPalette";

describe("CommandPalette", () => {
  const items = buildCommandPaletteItems(navFor(ROLE_CAPABILITIES.admin));

  it("includes key Zentinelle routes and onboarding", () => {
    const hrefs = items.map((item) => item.href);
    expect(hrefs).toEqual(
      expect.arrayContaining([
        "/dashboard",
        "/agents",
        "/traces",
        "/policies",
        "/agents/approvals",
        "/settings/identity",
        "/settings/mcp",
        "/compliance/ai-bom",
        "/usage/finops",
        "/onboarding",
      ]),
    );
  });

  it("filters routes and supports arrow + Enter keyboard navigation", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const onOpenChange = vi.fn();

    render(
      <CommandPalette
        open
        items={items}
        onSelect={onSelect}
        onOpenChange={onOpenChange}
      />,
    );

    const input = screen.getByRole("textbox", {
      name: "Search Zentinelle routes",
    });
    await user.type(input, "settings");
    await user.keyboard("{ArrowDown}{Enter}");

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect.mock.calls[0]?.[0]?.href).toMatch(/^\/settings/);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("shows an empty state when no routes match", async () => {
    const user = userEvent.setup();
    render(
      <CommandPalette
        open
        items={items}
        onSelect={() => {}}
        onOpenChange={() => {}}
      />,
    );

    await user.type(
      screen.getByRole("textbox", { name: "Search Zentinelle routes" }),
      "zzzz-no-match",
    );
    expect(screen.getByText("No matching routes")).toBeInTheDocument();
  });
});
