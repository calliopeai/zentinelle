import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import { ROLE_CAPABILITIES, navFor } from "../product";
import { CommandPalette, buildCommandPaletteItems } from "./CommandPalette";

const ALL_ITEMS = buildCommandPaletteItems(navFor(ROLE_CAPABILITIES.admin));

const meta = {
  title: "Shell/Command palette",
  component: CommandPalette,
  args: {
    open: true,
    items: ALL_ITEMS,
    onOpenChange: fn(),
    onSelect: fn(),
  },
} satisfies Meta<typeof CommandPalette>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Open: Story = {
  play: async ({ canvasElement, args }) => {
    const body = within(canvasElement.ownerDocument.body);
    const input = await body.findByRole("textbox", {
      name: "Search Zentinelle routes",
    });
    await userEvent.type(input, "finops");
    await expect(
      body.getByRole("button", { name: /FinOps Insights/ }),
    ).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    await expect(args.onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ href: "/usage/finops" }),
    );
  },
};

export const Filtered: Story = {
  args: {
    initialQuery: "mcp",
  },
};

export const Empty: Story = {
  args: {
    initialQuery: "nonexistent-route-xyz",
  },
};
