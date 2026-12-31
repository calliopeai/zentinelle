import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";

import { PostureTopbar } from "./PostureTopbar";

const meta = {
  title: "Shell/Posture topbar",
  component: PostureTopbar,
  args: {
    onOpenCommandPalette: fn(),
  },
} satisfies Meta<typeof PostureTopbar>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Enforcing: Story = {
  args: {
    posture: "enforcing",
    pendingApprovals: 0,
  },
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByTestId("posture-badge")).toHaveTextContent(
      "ENFORCING",
    );
    await userEvent.click(
      canvas.getByRole("button", { name: "Open command palette" }),
    );
    await expect(args.onOpenCommandPalette).toHaveBeenCalledTimes(1);
  },
};

export const PendingApprovals: Story = {
  args: {
    posture: "enforcing",
    pendingApprovals: 4,
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByRole("link", { name: "Pending approvals (4)" }),
    ).toBeInTheDocument();
  },
};

export const ShadowMode: Story = {
  args: {
    posture: "shadow",
    pendingApprovals: 1,
  },
};

export const Degraded: Story = {
  args: {
    posture: "degraded",
    pendingApprovals: 12,
  },
};

export const LightMode: Story = {
  globals: {
    ground: "mist",
  },
  args: {
    posture: "enforcing",
    pendingApprovals: 3,
  },
};
