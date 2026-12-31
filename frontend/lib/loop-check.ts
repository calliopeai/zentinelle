import { authenticatedFetch } from "@/lib/auth/fetch";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/+$/, "") || "/api/zentinelle/v1";

export interface LoopToolCall {
  tool: string;
  args?: unknown;
  status?: "ok" | "error";
  timestamp?: string | number;
}

export interface LoopCheckRequest {
  tool_calls: LoopToolCall[];
  max_repeats?: number;
  max_error_streak?: number;
  max_ping_pong_cycles?: number;
  max_calls_per_minute?: number;
}

export interface LoopSignal {
  type:
    | "identical_repeat"
    | "ping_pong_cycle"
    | "error_streak"
    | "velocity_burst"
    | string;
  detail: string;
  tool?: string;
  tools?: string[];
  call_hash?: string;
  count?: number;
  cycles?: number;
  streak?: number;
  calls_in_window?: number;
  window_seconds?: number;
  threshold?: number;
}

export interface LoopCheckResult {
  is_loop: boolean;
  recommended_action: "none" | "contain" | "stop";
  signals: LoopSignal[];
  total_calls: number;
}

export async function checkRunawayLoop(
  request: LoopCheckRequest,
  signal?: AbortSignal,
): Promise<LoopCheckResult> {
  const response = await authenticatedFetch(
    `${API_URL}/observability/loop-check`,
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(request),
    },
  );
  if (!response.ok) {
    let message = "Runaway loop check could not be completed.";
    try {
      const body = (await response.json()) as {
        error?: string;
        detail?: string;
      };
      if (body.error || body.detail) {
        message = body.error || body.detail || message;
      }
    } catch {
      // keep default message
    }
    throw new Error(message);
  }
  return (await response.json()) as LoopCheckResult;
}
