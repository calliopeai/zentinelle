import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, screen, userEvent, within } from "storybook/test";

import type { SessionEvidence } from "@/lib/sessions";
import type { TraceDetail, TraceSummary } from "@/lib/traces";

import type { Role } from "../../product";
import { ShellStory } from "../../storybook/ShellStory";
import {
  DEFAULT_TRACE_FILTERS,
  TracesScreen,
  type TracesScreenProps,
} from "./TracesScreen";

const sampleSessionEvidence: SessionEvidence = {
  schema: "zentinelle.session.evidence.v1",
  tenant_id: "00000000-0000-0000-0000-000000000001",
  session_id: "sess-prod-8821",
  harness: "claude",
  trace_ids: ["4bf92f3577b34da6a3ce929d0e0e4736"],
  agent_ids: ["support-triage-agent"],
  models_used: ["claude-3-7-sonnet"],
  tools_invoked: ["search_kb", "create_ticket"],
  policy_decisions: { allowed: 3, denied: 1, ask: 0 },
  total_tokens: 1558,
  total_cost_usd: 0.0142,
  outcome: "passed",
  started_at: "2026-12-28T06:50:12.000Z",
  ended_at: "2026-12-28T06:50:13.840Z",
  event_count: 2,
  usage_count: 1,
  evidence_digest:
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  timeline: [
    {
      occurred_at: "2026-12-28T06:50:12.120Z",
      kind: "span",
      event_type: "agent_host.span",
      span_id: "11f067aa0ba902b8",
      span_name: "llm.chat_completion",
      openinference_span_kind: "LLM",
      model: "claude-3-7-sonnet",
      duration_ms: 920,
    },
    {
      occurred_at: "2026-12-28T06:50:13.060Z",
      kind: "policy_decision",
      event_type: "policy_violation",
      tool_name: "shell_exec",
      decision: "deny",
      reason: "Tool shell_exec is denied by tool_permission policy.",
    },
  ],
};

const sampleTraces: TraceSummary[] = [
  {
    trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
    session_id: "sess-prod-8821",
    agent_id: "support-triage-agent",
    root_span_name: "agent.turn",
    span_count: 4,
    total_duration_ms: 1840,
    has_errors: false,
    started_at: "2026-12-28T06:50:12.000Z",
    models: ["claude-3-7-sonnet"],
  },
  {
    trace_id: "9a2c4f81e0b14d228f1a6b7c8d9e0f12",
    session_id: "sess-prod-8822",
    agent_id: "code-review-bot",
    root_span_name: "agent.review_pr",
    span_count: 3,
    total_duration_ms: 2450,
    has_errors: true,
    started_at: "2026-12-28T06:45:03.000Z",
    models: ["gpt-4o", "claude-3-7-sonnet"],
  },
];

const sampleDetail: TraceDetail = {
  trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
  session_id: "sess-prod-8821",
  agent_id: "support-triage-agent",
  total_duration_ms: 1840,
  span_count: 4,
  spans: [
    {
      span_id: "00f067aa0ba902b7",
      parent_span_id: "",
      span_name: "agent.turn",
      span_kind: 1,
      duration_ms: 1840,
      status: 1,
      occurred_at: "2026-12-28T06:50:12.000Z",
      offset_ms: 0,
      telemetry_attributes: {
        "openinference.span.kind": "AGENT",
        "session.id": "sess-prod-8821",
      },
    },
    {
      span_id: "11f067aa0ba902b8",
      parent_span_id: "00f067aa0ba902b7",
      span_name: "llm.chat_completion",
      span_kind: 3,
      duration_ms: 920,
      status: 1,
      occurred_at: "2026-12-28T06:50:12.120Z",
      offset_ms: 120,
      telemetry_attributes: {
        "openinference.span.kind": "LLM",
        "gen_ai.system": "anthropic",
        "gen_ai.request.model": "claude-3-7-sonnet",
        "gen_ai.usage.input_tokens": 1240,
        "gen_ai.usage.output_tokens": 318,
      },
    },
    {
      span_id: "22f067aa0ba902b9",
      parent_span_id: "00f067aa0ba902b7",
      span_name: "tool.search_kb",
      span_kind: 3,
      duration_ms: 410,
      status: 2,
      occurred_at: "2026-12-28T06:50:13.060Z",
      offset_ms: 1060,
      telemetry_attributes: {
        "openinference.span.kind": "TOOL",
        "tool.name": "search_kb",
        "error.type": "TimeoutError",
      },
    },
    {
      span_id: "33f067aa0ba902ba",
      parent_span_id: "11f067aa0ba902b8",
      span_name: "guardrail.pii_scan",
      span_kind: 1,
      duration_ms: 210,
      status: 1,
      occurred_at: "2026-12-28T06:50:13.520Z",
      offset_ms: 1520,
      telemetry_attributes: {
        "openinference.span.kind": "GUARDRAIL",
      },
    },
  ],
};

const meta = {
  title: "Activity/Traces",
  component: TracesScreen,
  parameters: { layout: "fullscreen" },
} satisfies Meta<typeof TracesScreen>;
export default meta;

type Story = StoryObj<typeof meta>;

function props(overrides: Partial<TracesScreenProps> = {}): TracesScreenProps {
  return {
    traces: { rows: sampleTraces },
    filters: DEFAULT_TRACE_FILTERS,
    onFiltersChange: fn(),
    onRefresh: fn(),
    selectedTraceId: null,
    selectedTrace: null,
    detailLoading: false,
    detailError: "",
    onSelectTrace: fn(),
    ...overrides,
  };
}

function screenStory(
  overrides: Partial<TracesScreenProps> = {},
  role: Role = "viewer",
): Story {
  return {
    args: props(overrides),
    render: (args) => (
      <ShellStory path="/traces" role={role} defaultAssistantHidden>
        <TracesScreen {...args} />
      </ShellStory>
    ),
  };
}

export const Default: Story = {
  ...screenStory(),
  play: async ({ args, canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(
      canvas.getByRole("button", { name: /^agent\.turn trace from/ }),
    );
    await expect(args.onSelectTrace).toHaveBeenCalledWith(
      "4bf92f3577b34da6a3ce929d0e0e4736",
    );
  },
};

export const WithWaterfallSelected: Story = {
  ...screenStory({
    selectedTraceId: sampleDetail.trace_id,
    selectedTrace: sampleDetail,
    selectedSessionId: sampleDetail.session_id,
    sessionEvidence: sampleSessionEvidence,
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole("heading", { name: "Trace waterfall" });
    await screen.findByText("llm.chat_completion");
    await screen.findByText("gen_ai.request.model=claude-3-7-sonnet");
  },
};

export const WithSessionEvidenceSelected: Story = {
  ...screenStory({
    selectedTraceId: sampleDetail.trace_id,
    selectedTrace: sampleDetail,
    selectedSessionId: sampleDetail.session_id,
    sessionEvidence: sampleSessionEvidence,
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(
      canvas.getByRole("tab", { name: "Session evidence" }),
    );
    await expect(
      await canvas.findByTestId("session-evidence-digest"),
    ).toHaveTextContent(sampleSessionEvidence.evidence_digest);
  },
};

export const Empty: Story = screenStory({ traces: { rows: [] } });

export const Loading: Story = screenStory({
  traces: { rows: [], loading: true },
});

export const LoadFailed: Story = screenStory({
  traces: {
    rows: [],
    error: { message: "Traces could not be loaded." },
    onRetry: fn(),
  },
});
