package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"path"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	// JSON-RPC 2.0 server error codes for Zentinelle MCP enforcement (#580).
	mcpErrCodeParse          = -32700
	mcpErrCodeInvalidRequest = -32600
	mcpErrCodePolicyDenied   = -32003
	mcpErrCodeDigestChanged  = -32004
)

// jsonRPCRequest represents an incoming MCP JSON-RPC 2.0 request.
type jsonRPCRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

// jsonRPCError represents the error object in a JSON-RPC 2.0 error response.
type jsonRPCError struct {
	Code    int         `json:"code"`
	Message string      `json:"message"`
	Data    interface{} `json:"data,omitempty"`
}

// jsonRPCErrorResponse represents a JSON-RPC 2.0 error envelope.
type jsonRPCErrorResponse struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Error   jsonRPCError    `json:"error"`
}

// mcpDigestStore maintains thread-safe in-memory SHA-256 manifest digest pins
// keyed by MCP server name to detect tool rug-pulls and schema mutations.
type mcpDigestStore struct {
	mu                 sync.RWMutex
	mcpManifestDigests map[string]string
}

func newMCPDigestStore() *mcpDigestStore {
	return &mcpDigestStore{
		mcpManifestDigests: make(map[string]string),
	}
}

// checkOrPin records digest on first sight for serverName. On subsequent calls,
// it compares against the pinned digest and reports (pinned, oldDigest, changed).
func (s *mcpDigestStore) checkOrPin(serverName, digest string) (firstSight bool, oldDigest string, changed bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	existing, ok := s.mcpManifestDigests[serverName]
	if !ok {
		s.mcpManifestDigests[serverName] = digest
		return true, "", false
	}
	if existing != digest {
		return false, existing, true
	}
	return false, existing, false
}

// handleMCPProxy proxies JSON-RPC 2.0 Model Context Protocol (MCP) requests
// at POST /mcp/<server-name> (and /mcp/<server-name>/...) with fail-closed
// Zentinelle policy enforcement, manifest digest pinning, and output DLP.
func (g *Gateway) handleMCPProxy(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	requestID := generateRequestID()
	w.Header().Set("X-Request-ID", requestID)

	if r.Method != http.MethodPost {
		writeJSONError(w, http.StatusMethodNotAllowed, "method_not_allowed", "POST only")
		return
	}

	// 1. Require X-Zentinelle-Key (fail-closed auth, same as LLM routes)
	agentKey := r.Header.Get("X-Zentinelle-Key")
	if agentKey == "" {
		logJSON("warn", "missing zentinelle key on mcp route", map[string]interface{}{
			"request_id": requestID,
			"path":       r.URL.Path,
			"remote":     r.RemoteAddr,
		})
		writeJSONError(w, http.StatusUnauthorized, "missing_key", "X-Zentinelle-Key header is required")
		return
	}

	// 2. Parse <server-name> and optional subpath from /mcp/<server-name>[/...]
	rest := strings.TrimPrefix(r.URL.Path, "/mcp/")
	serverName, subPath, hasSubPath := strings.Cut(rest, "/")
	upstreamBase := ""
	if serverName != "" && g.cfg.MCPUpstreams != nil {
		upstreamBase = strings.TrimRight(strings.TrimSpace(g.cfg.MCPUpstreams[serverName]), "/")
	}
	if serverName == "" || upstreamBase == "" {
		logJSON("warn", "unknown mcp server", map[string]interface{}{
			"request_id": requestID,
			"mcp_server": serverName,
			"path":       r.URL.Path,
		})
		writeJSONError(w, http.StatusNotFound, "unknown_mcp_server", fmt.Sprintf("unknown MCP server %q", serverName))
		return
	}

	// 3. Reject compressed request bodies so policy inspection always sees plaintext
	for _, enc := range r.Header.Values("Content-Encoding") {
		if enc = strings.TrimSpace(enc); enc != "" && !strings.EqualFold(enc, "identity") {
			writeJSONError(w, http.StatusUnsupportedMediaType, "unsupported_content_encoding",
				"compressed request bodies cannot be inspected; send the body uncompressed")
			return
		}
	}

	// 4. Read request body with size limit
	maxBytes := g.cfg.MaxResponseBytes
	if maxBytes <= 0 {
		maxBytes = 52428800
	}
	var body []byte
	var err error
	if r.Body != nil {
		body, err = io.ReadAll(io.LimitReader(r.Body, maxBytes+1))
		if err != nil {
			logJSON("error", "failed to read mcp request body", map[string]interface{}{
				"request_id": requestID,
				"mcp_server": serverName,
				"error":      err.Error(),
			})
			writeJSONError(w, http.StatusBadRequest, "body_read_error", "failed to read request body")
			return
		}
	}
	if int64(len(body)) > maxBytes {
		writeJSONError(w, http.StatusRequestEntityTooLarge, "request_too_large", "request exceeds configured limit")
		return
	}

	// 5. Parse JSON-RPC 2.0 request
	var rpcReq jsonRPCRequest
	if err := json.Unmarshal(body, &rpcReq); err != nil {
		writeJSONRPCError(w, http.StatusBadRequest, nil, mcpErrCodeParse, "Parse error: invalid JSON-RPC 2.0 payload")
		return
	}
	if rpcReq.Method == "" {
		writeJSONRPCError(w, http.StatusBadRequest, rpcReq.ID, mcpErrCodeInvalidRequest, "Invalid Request: missing method")
		return
	}

	// 6. Build policy action and context
	var params map[string]interface{}
	if len(rpcReq.Params) > 0 {
		_ = json.Unmarshal(rpcReq.Params, &params)
	}

	action, toolName, policyCtx := buildMCPPolicyContext(serverName, rpcReq.Method, params, requestID)

	// 7. Evaluate Zentinelle policy (also authenticates X-Zentinelle-Key fail-closed)
	policyStart := time.Now()
	policyResult := CheckActionPolicy(r.Context(), g.cfg, agentKey, action, policyCtx)
	metricPolicyCheckDuration.observe("", time.Since(policyStart).Seconds())
	g.stats.policyChecked(r.Context(), agentKey, policyResult)

	logJSON("info", "mcp policy check completed", map[string]interface{}{
		"request_id": requestID,
		"mcp_server": serverName,
		"method":     rpcReq.Method,
		"action":     action,
		"tool":       toolName,
		"allowed":    policyResult.Allowed,
		"reason":     policyResult.Reason,
	})

	providerLabel := "mcp:" + serverName
	if !policyResult.Allowed {
		logJSON("warn", "mcp request denied by policy", map[string]interface{}{
			"request_id": requestID,
			"mcp_server": serverName,
			"method":     rpcReq.Method,
			"tool":       toolName,
			"reason":     policyResult.Reason,
		})
		metricPolicyDenied.inc(labels("provider", providerLabel))
		g.stats.blocked.Add(1)
		writeJSONRPCError(w, http.StatusForbidden, rpcReq.ID, mcpErrCodePolicyDenied,
			fmt.Sprintf("Blocked by Zentinelle policy: %s", policyResult.Reason))
		return
	}

	// 8. Build upstream URL
	upstreamURL := upstreamBase
	if hasSubPath && subPath != "" {
		upstreamURL += path.Clean("/" + subPath)
	}
	if r.URL.RawQuery != "" {
		upstreamURL += "?" + r.URL.RawQuery
	}

	upstreamReq, err := http.NewRequestWithContext(r.Context(), r.Method, upstreamURL, bytes.NewReader(body))
	if err != nil {
		logJSON("error", "failed to create mcp upstream request", map[string]interface{}{
			"request_id": requestID,
			"mcp_server": serverName,
			"error":      err.Error(),
		})
		writeJSONError(w, http.StatusInternalServerError, "upstream_request_error", "failed to build upstream request")
		return
	}
	upstreamReq.ContentLength = int64(len(body))

	for key, vals := range r.Header {
		if ShouldForwardHeader(key) {
			for _, val := range vals {
				upstreamReq.Header.Add(key, val)
			}
		}
	}
	if upstreamReq.Header.Get("Content-Type") == "" {
		upstreamReq.Header.Set("Content-Type", "application/json")
	}
	upstreamReq.Header.Set("Accept-Encoding", "identity")
	upstreamReq.Header.Set("X-Request-ID", requestID)
	if parsed, err := url.Parse(upstreamBase); err == nil && parsed.Host != "" {
		upstreamReq.Host = parsed.Host
	}

	// 9. Forward request to MCP upstream
	upstreamStart := time.Now()
	upstreamResp, err := g.client.Do(upstreamReq)
	if err != nil {
		logJSON("error", "mcp upstream request failed", map[string]interface{}{
			"request_id": requestID,
			"mcp_server": serverName,
			"method":     rpcReq.Method,
			"error":      err.Error(),
		})
		metricUpstreamErrors.inc(labels("provider", providerLabel, "error_type", "request_failed"))
		writeJSONError(w, http.StatusBadGateway, "upstream_error", fmt.Sprintf("upstream request failed: %v", err))
		return
	}
	metricUpstreamDuration.observe(labels("provider", providerLabel), time.Since(upstreamStart).Seconds())
	defer upstreamResp.Body.Close()

	contentEncoding := upstreamResp.Header.Get("Content-Encoding")

	// 10. Inspect tools/list manifest digest pinning
	if rpcReq.Method == "tools/list" {
		respBody, err := bufferResponse(upstreamResp, maxBytes)
		var decoded []byte
		if err == nil {
			decoded, err = decodeBody(contentEncoding, respBody, maxBytes)
		}
		if err != nil {
			logJSON("warn", "mcp tools/list response could not be inspected", map[string]interface{}{
				"request_id": requestID,
				"mcp_server": serverName,
				"error":      err.Error(),
			})
			writeJSONError(w, http.StatusBadGateway, "inspection_failed", "response could not be inspected")
			return
		}

		if digest, ok := computeMCPToolsManifestDigest(decoded); ok {
			w.Header().Set("X-Zentinelle-MCP-Digest", digest)
			firstSight, oldDigest, changed := g.mcpDigests.checkOrPin(serverName, digest)
			if firstSight {
				logJSON("info", "mcp manifest digest pinned", map[string]interface{}{
					"request_id": requestID,
					"mcp_server": serverName,
					"digest":     digest,
				})
			} else if changed {
				logJSON("warn", "mcp manifest digest changed", map[string]interface{}{
					"request_id": requestID,
					"mcp_server": serverName,
					"old_digest": oldDigest,
					"new_digest": digest,
				})
				w.Header().Set("X-Zentinelle-MCP-Digest-Changed", "true")
				if g.cfg.MCPStrictDigestPin {
					metricPolicyDenied.inc(labels("provider", providerLabel))
					g.stats.blocked.Add(1)
					writeJSONRPCError(w, http.StatusForbidden, rpcReq.ID, mcpErrCodeDigestChanged,
						fmt.Sprintf("Blocked by Zentinelle MCP manifest pin: tool schema digest changed for %q", serverName))
					return
				}
			}
		}

		_ = deliverBuffered(w, upstreamResp, respBody)
		recordMCPMetrics(providerLabel, rpcReq.Method, upstreamResp.StatusCode, start)
		return
	}

	// 11. Output DLP filter on tools/call responses when required by policy
	if rpcReq.Method == "tools/call" && policyResult.OutputFilterRequired {
		respBody, err := bufferResponse(upstreamResp, maxBytes)
		var decoded []byte
		if err == nil {
			decoded, err = decodeBody(contentEncoding, respBody, maxBytes)
		}
		if err != nil {
			logJSON("warn", "mcp tool response could not be inspected", map[string]interface{}{
				"request_id": requestID,
				"mcp_server": serverName,
				"tool":       toolName,
				"error":      err.Error(),
			})
			writeJSONError(w, http.StatusBadGateway, "inspection_failed", "response could not be inspected")
			return
		}

		outputPolicyStart := time.Now()
		outcome := CheckOutputPolicy(r.Context(), g.cfg, agentKey, providerLabel, toolName, string(decoded), requestID)
		metricPolicyCheckDuration.observe("", time.Since(outputPolicyStart).Seconds())
		g.stats.policyChecked(r.Context(), agentKey, outcome)

		if !outcome.Allowed {
			logJSON("warn", "mcp tool response withheld by output filter", map[string]interface{}{
				"request_id": requestID,
				"mcp_server": serverName,
				"tool":       toolName,
				"reason":     outcome.Reason,
			})
			metricPolicyDenied.inc(labels("provider", providerLabel))
			g.stats.blocked.Add(1)
			writeJSONRPCError(w, http.StatusForbidden, rpcReq.ID, mcpErrCodePolicyDenied,
				fmt.Sprintf("Blocked by Zentinelle policy: %s", outcome.Reason))
			return
		}

		_ = deliverBuffered(w, upstreamResp, respBody)
		recordMCPMetrics(providerLabel, rpcReq.Method, upstreamResp.StatusCode, start)
		return
	}

	// 12. Forward response (SSE or standard JSON-RPC)
	if isStreamingResponse(upstreamResp.Header.Get("Content-Type")) {
		_, _ = streamResponse(w, upstreamResp, maxBytes)
	} else {
		_, _ = copyResponse(w, upstreamResp, maxBytes)
	}
	recordMCPMetrics(providerLabel, rpcReq.Method, upstreamResp.StatusCode, start)
}

func recordMCPMetrics(providerLabel, method string, statusCode int, start time.Time) {
	latencySec := time.Since(start).Seconds()
	metricRequests.inc(labels(
		"provider", providerLabel,
		"model", method,
		"status_code", strconv.Itoa(statusCode),
	))
	metricRequestDuration.observe(labels("provider", providerLabel), latencySec)
}

// buildMCPPolicyContext maps an MCP JSON-RPC method and params to the
// Zentinelle action name and evaluation context.
func buildMCPPolicyContext(serverName, method string, params map[string]interface{}, requestID string) (action string, toolName string, ctx map[string]interface{}) {
	ctx = map[string]interface{}{
		"mcp_server": serverName,
		"method":     method,
		"request_id": requestID,
	}

	switch method {
	case "tools/call":
		action = "mcp.tool_call"
		if params != nil {
			if name, ok := params["name"].(string); ok {
				toolName = name
				ctx["tool"] = name
				ctx["tool_name"] = name
			}
			if args, ok := params["arguments"]; ok {
				ctx["tool_args"] = args
			}
		}
	case "resources/read":
		action = "mcp.resource_read"
		if params != nil {
			if uri, ok := params["uri"].(string); ok {
				ctx["resource_uri"] = uri
			}
		}
	case "prompts/get":
		action = "mcp.prompt_get"
		if params != nil {
			if name, ok := params["name"].(string); ok {
				toolName = name
				ctx["tool"] = name
				ctx["tool_name"] = name
			}
			if args, ok := params["arguments"]; ok {
				ctx["tool_args"] = args
			}
		}
	default:
		action = "mcp.request"
	}

	return action, toolName, ctx
}

// computeMCPToolsManifestDigest computes a deterministic SHA-256 hex digest of
// the canonicalized result.tools JSON array from a tools/list response.
// Returns ("", false) if the response does not contain a result.tools array.
func computeMCPToolsManifestDigest(respBody []byte) (string, bool) {
	var envelope struct {
		Result struct {
			Tools json.RawMessage `json:"tools"`
		} `json:"result"`
	}
	if err := json.Unmarshal(respBody, &envelope); err != nil || len(envelope.Result.Tools) == 0 {
		return "", false
	}

	dec := json.NewDecoder(bytes.NewReader(envelope.Result.Tools))
	dec.UseNumber()
	var tools []interface{}
	if err := dec.Decode(&tools); err != nil {
		return "", false
	}

	// Canonicalize each tool object (encoding/json sorts all map keys
	// lexicographically and omits insignificant whitespace), then sort tool
	// entries so manifest ordering differences do not cause false positives.
	canonicalItems := make([]string, 0, len(tools))
	for _, item := range tools {
		b, err := json.Marshal(item)
		if err != nil {
			return "", false
		}
		canonicalItems = append(canonicalItems, string(b))
	}
	sort.Strings(canonicalItems)

	var buf bytes.Buffer
	buf.WriteByte('[')
	for i, item := range canonicalItems {
		if i > 0 {
			buf.WriteByte(',')
		}
		buf.WriteString(item)
	}
	buf.WriteByte(']')

	sum := sha256.Sum256(buf.Bytes())
	return hex.EncodeToString(sum[:]), true
}

// writeJSONRPCError writes a JSON-RPC 2.0 error response preserving the request ID.
func writeJSONRPCError(w http.ResponseWriter, status int, id json.RawMessage, code int, message string) {
	if len(bytes.TrimSpace(id)) == 0 {
		id = json.RawMessage("null")
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(jsonRPCErrorResponse{
		JSONRPC: "2.0",
		ID:      id,
		Error: jsonRPCError{
			Code:    code,
			Message: message,
		},
	})
}
