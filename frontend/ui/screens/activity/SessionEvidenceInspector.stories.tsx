import type { Meta, StoryObj } from "@storybook/react-vite";

import type { SessionEvidence } from "@/lib/sessions";

import { SessionEvidenceInspector } from "./SessionEvidenceInspector";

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
  event_count: 3,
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
    {
      occurred_at: "2026-12-28T06:50:13.840Z",
      kind: "task_outcome",
      event_type: "task_outcome",
      status: "passed",
      assertions_passed: true,
    },
  ],
};

const meta = {
  title: "Activity/Session Evidence Inspector",
  component: SessionEvidenceInspector,
  args: {
    sessionId: sampleSessionEvidence.session_id,
    evidence: sampleSessionEvidence,
  },
} satisfies Meta<typeof SessionEvidenceInspector>;
export default meta;

type Story = StoryObj<typeof meta>;

export const Default: Story = {};
export const Loading: Story = {
  args: { evidence: null, loading: true },
};
export const MissingSession: Story = {
  args: { sessionId: null, evidence: null },
};
export const LoadFailed: Story = {
  args: {
    evidence: null,
    error: "Session evidence could not be loaded.",
  },
};
