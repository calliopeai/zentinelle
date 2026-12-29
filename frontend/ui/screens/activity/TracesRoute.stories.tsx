import type { Meta, StoryObj } from "@storybook/react-vite";
import { screen, userEvent, within } from "storybook/test";

import type { TraceDetail, TraceSummary } from "@/lib/traces";

import { ShellStory } from "../../storybook/ShellStory";
import { TracesRoute, type TracesClient } from "./TracesRoute";

const mockTraces: TraceSummary[] = [
  {
    trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
    session_id: "sess-route-1",
    agent_id: "support-triage-agent",
    root_span_name: "agent.turn",
    span_count: 2,
    total_duration_ms: 950,
    has_errors: false,
    started_at: "2026-12-28T06:50:12.000Z",
    models: ["claude-3-7-sonnet"],
  },
];

const mockDetail: TraceDetail = {
  trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
  session_id: "sess-route-1",
  agent_id: "support-triage-agent",
  total_duration_ms: 950,
  span_count: 2,
  spans: [
    {
      span_id: "00f067aa0ba902b7",
      parent_span_id: "",
      span_name: "agent.turn",
      span_kind: 1,
      duration_ms: 950,
      status: 1,
      occurred_at: "2026-12-28T06:50:12.000Z",
      offset_ms: 0,
      telemetry_attributes: { "openinference.span.kind": "AGENT" },
    },
    {
      span_id: "11f067aa0ba902b8",
      parent_span_id: "00f067aa0ba902b7",
      span_name: "llm.chat_completion",
      span_kind: 3,
      duration_ms: 720,
      status: 1,
      occurred_at: "2026-12-28T06:50:12.150Z",
      offset_ms: 150,
      telemetry_attributes: {
        "openinference.span.kind": "LLM",
        "gen_ai.request.model": "claude-3-7-sonnet",
      },
    },
  ],
};

function mockClient(
  options: { fail?: boolean; empty?: boolean } = {},
): TracesClient {
  return {
    list: async () => {
      if (options.fail) throw new Error("Traces could not be loaded.");
      return options.empty ? [] : mockTraces;
    },
    detail: async () => mockDetail,
  };
}

const meta = {
  title: "Activity/Routes/Traces",
  component: TracesRoute,
  parameters: { layout: "fullscreen" },
  args: { client: mockClient() },
  render: (args) => (
    <ShellStory path="/traces" role="viewer" defaultAssistantHidden>
      <TracesRoute {...args} />
    </ShellStory>
  ),
} satisfies Meta<typeof TracesRoute>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const row = await canvas.findByRole("button", {
      name: /^agent\.turn trace from/,
    });
    await userEvent.click(row);
    await screen.findByText("llm.chat_completion");
  },
};

export const Empty: Story = { args: { client: mockClient({ empty: true }) } };

export const LoadFailed: Story = {
  args: { client: mockClient({ fail: true }) },
};
