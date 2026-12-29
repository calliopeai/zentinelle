import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, within } from "storybook/test";

import {
  OVERVIEW_NOW,
  degradedFleetEffectiveness,
  fleetEffectiveness,
  overviewMocks,
} from "../../storybook/fixtures/overview";
import { ShellStory } from "../../storybook/ShellStory";
import {
  OverviewConnected,
  type OverviewRestClient,
} from "./OverviewConnected";

const quietRest: OverviewRestClient = {
  effectiveness: async () => null,
  pendingApprovals: async () => null,
};

const fullRest: OverviewRestClient = {
  effectiveness: async () => fleetEffectiveness,
  pendingApprovals: async () => 5,
};

const failingRest: OverviewRestClient = {
  effectiveness: async () => {
    throw new Error("Effectiveness service unavailable");
  },
  pendingApprovals: async () => {
    throw new Error("Approvals service unavailable");
  },
};

/**
 * The Overview on the app's own hooks, answered by mocks of the operations
 * it sends: DashboardStats, GetRiskStats, ComplianceAlerts, plus the
 * best-effort REST reads (effectiveness and pending approvals).
 */
const meta = {
  title: "Screens/Overview/OverviewConnected",
  component: OverviewConnected,
  parameters: { layout: "fullscreen" },
  args: { canMutate: true, now: OVERVIEW_NOW, client: quietRest },
  decorators: [
    (Story) => (
      <ShellStory path="/dashboard" role="operator" defaultAssistantHidden>
        <Story />
      </ShellStory>
    ),
  ],
} satisfies Meta<typeof OverviewConnected>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Populated: Story = {
  parameters: { graphql: { mocks: overviewMocks.full } },
  args: { pendingApprovals: 4, stagedChanges: 2 },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole("link", { name: "3 open alerts" }),
    ).toHaveAttribute("href", "/alerts");
    await expect(
      canvas.getByRole("link", { name: "3 open incidents" }),
    ).toBeInTheDocument();
  },
};

export const Empty: Story = {
  parameters: { graphql: { mocks: overviewMocks.empty } },
  play: async ({ canvasElement }) => {
    await expect(
      await within(canvasElement).findByText("Nothing needs attention"),
    ).toBeInTheDocument();
  },
};

export const Loading: Story = {
  parameters: { graphql: { mocks: overviewMocks.loading } },
};

export const Failed: Story = {
  parameters: { graphql: { mocks: overviewMocks.error } },
  play: async ({ canvasElement }) => {
    await expect(
      await within(canvasElement).findByText("Could not load the overview"),
    ).toBeInTheDocument();
  },
};

export const PartialError: Story = {
  parameters: { graphql: { mocks: overviewMocks.partial } },
  play: async ({ canvasElement }) => {
    await expect(
      await within(canvasElement).findByText("Some signals could not be read"),
    ).toBeInTheDocument();
  },
};

/** REST effectiveness and pending approvals land alongside GraphQL. */
export const WithRestSignals: Story = {
  parameters: { graphql: { mocks: overviewMocks.full } },
  args: { client: fullRest },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText("91.4 / 100")).toBeInTheDocument();
    await expect(
      await canvas.findByRole("link", {
        name: "5 actions waiting for approval",
      }),
    ).toHaveAttribute("href", "/agents/approvals");
  },
};

/** Secondary REST failures degrade silently so Overview still renders. */
export const RestFailureGraceful: Story = {
  parameters: { graphql: { mocks: overviewMocks.full } },
  args: { client: failingRest },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole("link", { name: "3 open alerts" }),
    ).toBeInTheDocument();
  },
};

export const WithThrashingWarning: Story = {
  parameters: { graphql: { mocks: overviewMocks.full } },
  args: {
    client: {
      effectiveness: async () => degradedFleetEffectiveness,
      pendingApprovals: async () => 2,
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole("link", {
        name: "2 thrashing sessions detected",
      }),
    ).toBeInTheDocument();
  },
};
