package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
)

// PolicyResult holds the outcome of a policy evaluation.
type PolicyResult struct {
	Allowed  bool   `json:"allowed"`
	Reason   string `json:"reason"`
	TraceID  string `json:"trace_id"`
	Decision string `json:"decision"`

	// OutputFilterRequired reports that this tenant has an enabled output
	// filter, so the response must be examined before the caller sees it.
	//
	// The gateway cannot work this out for itself: it holds an agent key, not
	// a database, while the Django proxy queries Policy directly. Without
	// being told, it streamed every response straight through, and an agent
	// connected through the SDK proxy bypassed output filtering that applied
	// to everyone on the Django path (#218).
	OutputFilterRequired bool `json:"output_filter_required"`

	// DowngradeModel, when non-empty, instructs the gateway to rewrite the
	// request's target model to a lower-cost model for budget-aware routing (#583).
	DowngradeModel string `json:"downgrade_model,omitempty"`

	// outcome is how Zentinelle answered, which the cluster heartbeat reports
	// on (#391). CheckPolicy sets it; the zero value is a check that got no
	// usable answer, so every fallback is counted as one by construction.
	outcome policyOutcome
}

type policyOutcome int

const (
	// policyUnanswered: Zentinelle could not be reached, timed out, failed
	// (5xx), or sent something unreadable.
	policyUnanswered policyOutcome = iota
	// policyRefused: Zentinelle refused the agent's key or request (4xx). That
	// is an answer, and says nothing against Zentinelle's health.
	policyRefused
	// policyDecided: Zentinelle knew the agent and allowed or denied the request.
	policyDecided
)

// PolicyRequest is the body sent to Zentinelle's evaluate endpoint.
type PolicyRequest struct {
	AgentID string                 `json:"agent_id,omitempty"`
	Action  string                 `json:"action"`
	Context map[string]interface{} `json:"context"`
}

// CheckPolicy evaluates a request against Zentinelle policies.
// A failed check cannot authorize a request: this service authenticates the key too.
func CheckPolicy(ctx context.Context, cfg *Config, agentKey string, provider string, model string, requestContext ...map[string]interface{}) PolicyResult {
	reqBody := PolicyRequest{
		AgentID: "", // Zentinelle resolves the agent from the key
		Action:  "llm:invoke",
		Context: map[string]interface{}{
			"provider": provider,
		},
	}
	if len(requestContext) > 0 {
		for key, value := range requestContext[0] {
			reqBody.Context[key] = value
		}
	}
	if model != "" {
		reqBody.Context["model"] = model
	}

	return evaluatePolicy(ctx, cfg, agentKey, reqBody, "policy")
}

// CheckActionPolicy evaluates an arbitrary action (such as MCP tool calls,
// resource reads, or prompt fetches) against Zentinelle policies with the
// same fail-closed guarantees as CheckPolicy.
func CheckActionPolicy(ctx context.Context, cfg *Config, agentKey string, action string, reqCtx map[string]interface{}) PolicyResult {
	ctxCopy := make(map[string]interface{}, len(reqCtx))
	for k, v := range reqCtx {
		ctxCopy[k] = v
	}
	reqBody := PolicyRequest{
		AgentID: "",
		Action:  action,
		Context: ctxCopy,
	}
	return evaluatePolicy(ctx, cfg, agentKey, reqBody, "policy")
}

func evaluatePolicy(ctx context.Context, cfg *Config, agentKey string, reqBody PolicyRequest, label string) PolicyResult {
	bodyBytes, err := json.Marshal(reqBody)
	if err != nil {
		return policyFallback(cfg, fmt.Sprintf("failed to marshal %s request: %v", label, err))
	}

	policyCtx, cancel := context.WithTimeout(ctx, cfg.PolicyTimeout)
	defer cancel()

	url := cfg.ZentinelleURL + "/api/zentinelle/v1/evaluate"
	req, err := http.NewRequestWithContext(policyCtx, http.MethodPost, url, bytes.NewReader(bodyBytes))
	if err != nil {
		return policyFallback(cfg, fmt.Sprintf("failed to create %s request: %v", label, err))
	}

	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Zentinelle-Key", agentKey)
	cfg.ApplyIdentityHeaders(req)

	resp, err := policyClient.Do(req)
	if err != nil {
		return policyFallback(cfg, fmt.Sprintf("%s check failed: %v", label, err))
	}
	defer resp.Body.Close()

	// Read response body with a reasonable limit
	respBody, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20)) // 1MB max
	if err != nil {
		return policyFallback(cfg, fmt.Sprintf("failed to read %s response: %v", label, err))
	}

	if resp.StatusCode != http.StatusOK {
		result := policyFallback(cfg, fmt.Sprintf("%s check returned status %d", label, resp.StatusCode))
		if resp.StatusCode >= http.StatusBadRequest && resp.StatusCode < http.StatusInternalServerError {
			result.outcome = policyRefused
		}
		return result
	}

	var result PolicyResult
	if err := json.Unmarshal(respBody, &result); err != nil {
		return policyFallback(cfg, fmt.Sprintf("failed to parse %s response: %v", label, err))
	}

	var extra struct {
		EffectiveConfig map[string]interface{} `json:"effective_config"`
		Context         map[string]interface{} `json:"context"`
	}
	if err := json.Unmarshal(respBody, &extra); err == nil {
		result.DowngradeModel = resolveDowngradeModel(result.DowngradeModel, extra.EffectiveConfig, extra.Context)
	}

	result.outcome = policyDecided
	return result
}

func resolveDowngradeModel(topLevel string, effectiveConfig, ctx map[string]interface{}) string {
	if m := strings.TrimSpace(topLevel); m != "" {
		return m
	}
	for _, container := range []map[string]interface{}{effectiveConfig, ctx} {
		if container == nil {
			continue
		}
		if raw, ok := container["downgrade_model"].(string); ok {
			if m := strings.TrimSpace(raw); m != "" {
				return m
			}
		}
	}
	return ""
}

// policyFallback returns the appropriate result when the policy service is unreachable.
func policyFallback(cfg *Config, reason string) PolicyResult {
	// Every path into here is a policy check that could not be completed,
	// which is the thing the error counter is for. Counted centrally so a new
	// failure mode is counted by construction rather than by remembering.
	metricPolicyCheckErrors.inc(labels("error_type", policyErrorType(reason)))

	return PolicyResult{
		Allowed: false,
		Reason:  fmt.Sprintf("fail-closed: %s", reason),
	}
}

// CheckOutputPolicy evaluates a completed response against the tenant's output
// filters. It is only called when the request-time check reported
// OutputFilterRequired, because it costs the response its incrementality: the
// body has to be whole before it can be judged, so a streamed answer arrives at
// the client in one piece rather than token by token.
//
// The same fail-open/fail-closed rule as the request check applies. An output
// filter exists to stop something leaving, so on a fail-closed deployment a
// filter that cannot be reached withholds the response rather than releasing
// it unexamined.
func CheckOutputPolicy(ctx context.Context, cfg *Config, agentKey string, provider string, model string, output string, requestID ...string) PolicyResult {
	reqBody := PolicyRequest{
		AgentID: "",
		Action:  "llm:response",
		Context: map[string]interface{}{
			"provider":    provider,
			"output_text": output,
		},
	}
	if model != "" {
		reqBody.Context["model"] = model
	}
	if len(requestID) > 0 && requestID[0] != "" {
		reqBody.Context["request_id"] = requestID[0]
	}

	return evaluatePolicy(ctx, cfg, agentKey, reqBody, "output policy")
}

// policyErrorType reduces a failure to one of a few kinds. The message itself
// is never a label: it carries a URL and an error string, so it is unbounded.
func policyErrorType(reason string) string {
	switch {
	case strings.Contains(reason, "context deadline exceeded"), strings.Contains(reason, "Timeout"):
		return "timeout"
	case strings.Contains(reason, "returned status"):
		return "bad_status"
	case strings.Contains(reason, "failed to parse"), strings.Contains(reason, "failed to marshal"):
		return "malformed"
	case strings.Contains(reason, "check failed"):
		return "unreachable"
	default:
		return "other"
	}
}
