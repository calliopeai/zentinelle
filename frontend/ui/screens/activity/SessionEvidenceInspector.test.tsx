import { UIProvider } from "@calliopelabs/ui";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { describe, expect, it, vi } from "vitest";

import type { SessionEvidence, SessionSummary } from "@/lib/sessions";
import type { TraceDetail, TraceSummary } from "@/lib/traces";
import messages from "@/messages/en.json";

import { DEFAULT_TRACE_FILTERS, TracesScreen } from "./TracesScreen";

function wrap(ui: React.ReactNode) {
  return (
    <NextIntlClientProvider locale="en" messages={messages}>
      <UIProvider>{ui}</UIProvider>
    </NextIntlClientProvider>
  );
}

const traceRow: TraceSummary = {
  trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
  session_id: "sess-prod-8821",
  agent_id: "support-triage-agent",
  root_span_name: "agent.turn",
  span_count: 2,
  total_duration_ms: 1200,
  has_errors: false,
  started_at: "2026-12-28T06:50:12.000Z",
  models: ["claude-3-7-sonnet"],
};

const traceDetail: TraceDetail = {
  trace_id: traceRow.trace_id,
  session_id: traceRow.session_id,
  agent_id: traceRow.agent_id,
  total_duration_ms: 1200,
  span_count: 2,
  spans: [
    {
      span_id: "span-1",
      parent_span_id: "",
      span_name: "agent.turn",
      span_kind: 1,
      duration_ms: 1200,
      status: 1,
      occurred_at: "2026-12-28T06:50:12.000Z",
      offset_ms: 0,
      telemetry_attributes: {
        "openinference.span.kind": "AGENT",
        "gen_ai.request.model": "claude-3-7-sonnet",
      },
    },
  ],
};

const evidence: SessionEvidence = {
  schema: "zentinelle.session.evidence.v1",
  tenant_id: "tenant-1",
  session_id: "sess-prod-8821",
  harness: "claude",
  trace_ids: [traceRow.trace_id],
  agent_ids: ["support-triage-agent"],
  models_used: ["claude-3-7-sonnet"],
  tools_invoked: ["search_kb", "create_ticket"],
  policy_decisions: { allowed: 4, denied: 1, ask: 1 },
  total_tokens: 2048,
  total_cost_usd: 0.0215,
  outcome: "passed",
  started_at: "2026-12-28T06:50:12.000Z",
  ended_at: "2026-12-28T06:50:13.200Z",
  event_count: 2,
  usage_count: 1,
  evidence_digest:
    "a665a45920422f9d417e4867efdc4fb8a04a1f3fff1fa07e998e86f7f7a27ae3",
  timeline: [
    {
      occurred_at: "2026-12-28T06:50:12.100Z",
      kind: "tool_call",
      event_type: "tool_call",
      tool_name: "search_kb",
      openinference_span_kind: "TOOL",
    },
    {
      occurred_at: "2026-12-28T06:50:12.500Z",
      kind: "policy_decision",
      event_type: "policy_violation",
      tool_name: "shell_exec",
      decision: "deny",
      reason: "Blocked by tool containment policy",
    },
  ],
};

const sessions: SessionSummary[] = [
  {
    session_id: "sess-prod-8821",
    harness: "claude",
    agent_ids: ["support-triage-agent"],
    trace_count: 1,
    event_count: 2,
    models_used: ["claude-3-7-sonnet"],
    policy_decisions: { allowed: 4, denied: 1, ask: 1 },
    outcome: "passed",
    started_at: "2026-12-28T06:50:12.000Z",
    ended_at: "2026-12-28T06:50:13.200Z",
  },
];

describe("TracesScreen split-pane inspector & #500 SessionEvidenceInspector", () => {
  it("renders split-pane waterfall and switches to retained session evidence with digest and copy action", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });

    const onSelectSession = vi.fn();
    render(
      wrap(
        <TracesScreen
          traces={{ rows: [traceRow] }}
          filters={DEFAULT_TRACE_FILTERS}
          onFiltersChange={vi.fn()}
          onRefresh={vi.fn()}
          selectedTraceId={traceRow.trace_id}
          selectedTrace={traceDetail}
          onSelectTrace={vi.fn()}
          sessions={sessions}
          selectedSessionId={traceRow.session_id}
          sessionEvidence={evidence}
          onSelectSession={onSelectSession}
        />,
      ),
    );

    // Waterfall pane is visible side-by-side
    expect(
      screen.getByRole("heading", { name: "Trace waterfall" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("openinference.span.kind=AGENT"),
    ).toBeInTheDocument();

    // Switch to #500 Session evidence tab
    await user.click(screen.getByRole("tab", { name: "Session evidence" }));
    expect(screen.getByTestId("session-evidence-digest")).toHaveTextContent(
      evidence.evidence_digest,
    );
    expect(screen.getAllByText("claude").length).toBeGreaterThan(0);
    expect(screen.getAllByText("search_kb").length).toBeGreaterThan(0);
    expect(
      screen.getByText("Blocked by tool containment policy"),
    ).toBeInTheDocument();
    expect(screen.getByText("4 allowed")).toBeInTheDocument();
    expect(screen.getByText("1 denied")).toBeInTheDocument();

    // Copy JSON bundle
    await user.click(screen.getByRole("button", { name: "Copy JSON" }));
    expect(writeText).toHaveBeenCalledWith(JSON.stringify(evidence, null, 2));

    // Recent session shortcut triggers callback
    await user.click(
      screen.getByRole("button", { name: /sess-prod-8821/ }),
    );
    expect(onSelectSession).toHaveBeenCalledWith("sess-prod-8821");
  });
});
