package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

// buildEventStreamFrame constructs a binary AWS EventStream frame:
// [total_len:4][headers_len:4][prelude_crc:4][headers][payload][msg_crc:4]
func buildEventStreamFrame(headers, payload []byte) []byte {
	totalLen := 16 + len(headers) + len(payload)
	buf := make([]byte, totalLen)
	binary.BigEndian.PutUint32(buf[0:4], uint32(totalLen))
	binary.BigEndian.PutUint32(buf[4:8], uint32(len(headers)))
	// prelude_crc (bytes 8..12) and msg_crc (last 4 bytes) left zeroed;
	// extractEventStreamPayloads parses the framing lengths directly.
	copy(buf[12:12+len(headers)], headers)
	copy(buf[12+len(headers):12+len(headers)+len(payload)], payload)
	return buf
}

// --- AWS Bedrock converse-stream binary EventStream tests (#577) ---

func TestExtractEventStreamPayloads(t *testing.T) {
	frame1 := buildEventStreamFrame([]byte("hdr1"), []byte(`{"contentBlockIndex":0,"delta":{"text":"hello "}}`))
	// Non-JSON payload frame should be skipped cleanly.
	frameNonJSON := buildEventStreamFrame([]byte("hdr2"), []byte("not-json"))
	frame2 := buildEventStreamFrame(nil, []byte(`{"metadata":{"usage":{"inputTokens":12,"outputTokens":8}}}`))
	// Trailing truncated frame should stop decoding without panicking.
	truncated := []byte{0x00, 0x00, 0x00, 0x40, 0x00, 0x00, 0x00, 0x00, 0, 0, 0, 0, 0, 0, 0, 0}

	var stream bytes.Buffer
	stream.Write(frame1)
	stream.Write(frameNonJSON)
	stream.Write(frame2)
	stream.Write(truncated)

	payloads := extractEventStreamPayloads(stream.Bytes())
	if len(payloads) != 2 {
		t.Fatalf("extractEventStreamPayloads returned %d payloads, want 2", len(payloads))
	}
	if !bytes.Contains(payloads[0], []byte(`"hello "`)) {
		t.Errorf("payload[0] = %q, want delta text", string(payloads[0]))
	}
	if !bytes.Contains(payloads[1], []byte(`"inputTokens":12`)) {
		t.Errorf("payload[1] = %q, want metadata usage", string(payloads[1]))
	}
}

func TestExtractStreamTextBedrockEventStream(t *testing.T) {
	// Secret split across two Bedrock converse-stream binary EventStream frames.
	var stream bytes.Buffer
	stream.Write(buildEventStreamFrame([]byte("event"), []byte(`{"contentBlockIndex":0,"delta":{"text":"Token is sk-live-"}}`)))
	stream.Write(buildEventStreamFrame([]byte("event"), []byte(`{"contentBlockDelta":{"delta":{"text":"bedrock-998877"}}}`)))
	stream.Write(buildEventStreamFrame([]byte("meta"), []byte(`{"usage":{"inputTokens":20,"outputTokens":10}}`)))

	got := extractStreamText("application/vnd.amazon.eventstream", stream.Bytes())
	want := "Token is sk-live-bedrock-998877"
	if got != want {
		t.Errorf("extractStreamText(eventstream) = %q, want %q", got, want)
	}
}

func TestExtractUsageBedrockEventStream(t *testing.T) {
	var stream bytes.Buffer
	stream.Write(buildEventStreamFrame([]byte("delta"), []byte(`{"delta":{"text":"part 1"}}`)))
	stream.Write(buildEventStreamFrame([]byte("meta"), []byte(`{
		"metadata": {
			"usage": {
				"inputTokens": 100,
				"outputTokens": 35,
				"cacheReadInputTokens": 60,
				"cacheWriteInputTokens": 15
			}
		}
	}`)))

	usage := ExtractUsage(stream.Bytes(), "bedrock")
	if !usage.Reported {
		t.Fatal("ExtractUsage(bedrock eventstream) Reported = false, want true")
	}
	if usage.PromptTokens != 175 {
		t.Errorf("PromptTokens = %d, want 175 (100 + 60 + 15)", usage.PromptTokens)
	}
	if usage.CompletionTokens != 35 {
		t.Errorf("CompletionTokens = %d, want 35", usage.CompletionTokens)
	}
	if usage.CacheReadTokens != 60 {
		t.Errorf("CacheReadTokens = %d, want 60", usage.CacheReadTokens)
	}
	if usage.CacheWriteTokens != 15 {
		t.Errorf("CacheWriteTokens = %d, want 15", usage.CacheWriteTokens)
	}
}

// --- SSE chunk-boundary text delta concatenation tests (#577) ---

func TestSSETextConcatenatesSplitSecretAcrossChunks(t *testing.T) {
	openaiSSE := strings.Join([]string{
		`data: {"id":"chatcmpl-1","choices":[{"delta":{"role":"assistant","content":"Your key is sk-live-"}}]}`,
		``,
		`data: {"id":"chatcmpl-1","choices":[{"delta":{"content":"secret-424242"}}]}`,
		``,
		`data: [DONE]`,
		``,
	}, "\n")

	gotOpenAI := sseText([]byte(openaiSSE))
	if !strings.Contains(gotOpenAI, "sk-live-secret-424242") {
		t.Errorf("OpenAI sseText failed to reassemble split secret: %q", gotOpenAI)
	}
	if strings.Contains(gotOpenAI, "[DONE]") {
		t.Errorf("OpenAI sseText retained [DONE] marker: %q", gotOpenAI)
	}

	anthropicSSE := strings.Join([]string{
		`event: content_block_delta`,
		`data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"AKIAIOSFODNN"}}`,
		``,
		`event: content_block_delta`,
		`data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"7EXAMPLE"}}`,
		``,
	}, "\n")

	gotAnthropic := sseText([]byte(anthropicSSE))
	if gotAnthropic != "AKIAIOSFODNN7EXAMPLE" {
		t.Errorf("Anthropic sseText = %q, want %q", gotAnthropic, "AKIAIOSFODNN7EXAMPLE")
	}
}

// --- Output policy request_id correlation & stats tests (#577) ---

func TestOutputPolicyPassesRequestIDAndIncrementsStats(t *testing.T) {
	var mu sync.Mutex
	var invokeReqID, responseReqID, seenOutput string

	control := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasSuffix(r.URL.Path, "/evaluate"):
			var body struct {
				Action  string                 `json:"action"`
				Context map[string]interface{} `json:"context"`
			}
			_ = json.NewDecoder(r.Body).Decode(&body)
			mu.Lock()
			if body.Action == "llm:invoke" {
				invokeReqID, _ = body.Context["request_id"].(string)
				mu.Unlock()
				w.Write([]byte(`{"allowed":true,"output_filter_required":true}`))
				return
			}
			responseReqID, _ = body.Context["request_id"].(string)
			seenOutput, _ = body.Context["output_text"].(string)
			mu.Unlock()
			if strings.Contains(seenOutput, "sk-live-secret-424242") {
				w.Write([]byte(`{"allowed":false,"reason":"secret leaked in stream"}`))
				return
			}
			w.Write([]byte(`{"allowed":true}`))
		case strings.HasSuffix(r.URL.Path, "/gateway/provider-key"):
			_ = json.NewEncoder(w).Encode(map[string]string{"provider": "openai", "api_key": "sk-stored"})
		default:
			w.WriteHeader(http.StatusAccepted)
		}
	}))
	t.Cleanup(control.Close)

	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		w.WriteHeader(http.StatusOK)
		w.Write([]byte("data: {\"choices\":[{\"delta\":{\"content\":\"leak: sk-live-\"}}]}\n\n"))
		w.Write([]byte("data: {\"choices\":[{\"delta\":{\"content\":\"secret-424242\"}}]}\n\n"))
		w.Write([]byte("data: [DONE]\n\n"))
	}))
	t.Cleanup(upstream.Close)
	pointProviderAt(t, "openai", upstream.URL)

	gw := NewGateway(storedKeyConfig(control.URL))

	req := httptest.NewRequest(http.MethodPost, "/v1/chat/completions", strings.NewReader(`{"model":"gpt-4o","stream":true}`))
	req.Header.Set("X-Zentinelle-Key", "sk_agent_tenant_a")
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	gw.ServeHTTP(w, req)

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 (output_filtered); body = %s", w.Code, w.Body.String())
	}

	headerReqID := w.Header().Get("X-Request-ID")
	mu.Lock()
	gotInvokeID, gotResponseID, gotOutput := invokeReqID, responseReqID, seenOutput
	mu.Unlock()

	if headerReqID == "" || gotInvokeID != headerReqID || gotResponseID != headerReqID {
		t.Errorf("request_id mismatch: header=%q invoke=%q response=%q", headerReqID, gotInvokeID, gotResponseID)
	}
	if !strings.Contains(gotOutput, "sk-live-secret-424242") {
		t.Errorf("output filter did not receive reassembled split secret: %q", gotOutput)
	}

	snap := gw.stats.snapshot()
	if snap.checksAnswered != 2 {
		t.Errorf("checksAnswered = %d, want 2 (request check + output check)", snap.checksAnswered)
	}
	if snap.checksUnanswered != 0 {
		t.Errorf("checksUnanswered = %d, want 0", snap.checksUnanswered)
	}
	if snap.blocked != 1 {
		t.Errorf("blocked = %d, want 1", snap.blocked)
	}
}

func TestOutputPolicyFailureRecordsUnansweredStat(t *testing.T) {
	control := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasSuffix(r.URL.Path, "/evaluate"):
			var body struct {
				Action string `json:"action"`
			}
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body.Action == "llm:invoke" {
				w.Write([]byte(`{"allowed":true,"output_filter_required":true}`))
				return
			}
			w.WriteHeader(http.StatusInternalServerError)
		case strings.HasSuffix(r.URL.Path, "/gateway/provider-key"):
			_ = json.NewEncoder(w).Encode(map[string]string{"provider": "openai", "api_key": "sk-stored"})
		default:
			w.WriteHeader(http.StatusAccepted)
		}
	}))
	t.Cleanup(control.Close)

	upstream, _ := recordingUpstream(t)
	pointProviderAt(t, "openai", upstream.URL)

	gw := NewGateway(storedKeyConfig(control.URL))
	w := proxyRequest(gw, "/v1/chat/completions", "sk_agent_tenant_a", nil)
	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 fail-closed on output check 500", w.Code)
	}

	snap := gw.stats.snapshot()
	if snap.checksAnswered != 1 || snap.checksUnanswered != 1 {
		t.Errorf("stats = answered:%d unanswered:%d, want answered:1 unanswered:1",
			snap.checksAnswered, snap.checksUnanswered)
	}
}

// --- Multi-provider routing, config & usage tests (#573) ---

func TestMultiProviderDetectionAndRoutes(t *testing.T) {
	tests := []struct {
		path         string
		wantProvider string
		wantPath     string
		wantInfer    bool
	}{
		{"/proxy/vllm/chat/completions", "vllm", "/v1/chat/completions", true},
		{"/proxy/vllm/v1/responses", "vllm", "/v1/responses", true},
		{"/proxy/vllm/v1/embeddings", "vllm", "/v1/embeddings", true},
		{"/proxy/vllm/models", "vllm", "/v1/models", false},
		{"/proxy/ollama/chat/completions", "ollama", "/v1/chat/completions", true},
		{"/proxy/ollama/v1/embeddings", "ollama", "/v1/embeddings", true},
		{"/proxy/ollama/files", "ollama", "/v1/files", false},
		{"/proxy/openai_compatible/chat/completions", "openai_compatible", "/v1/chat/completions", true},
		{"/proxy/openai_compatible/v1/responses", "openai_compatible", "/v1/responses", true},
		{"/proxy/openai_compatible/v1/embeddings", "openai_compatible", "/v1/embeddings", true},
		{"/openai/deployments/gpt-4o/chat/completions", "azure_openai", "/openai/deployments/gpt-4o/chat/completions", true},
		{"/openai/deployments/text-embedding-3/embeddings", "azure_openai", "/openai/deployments/text-embedding-3/embeddings", true},
		{"/proxy/azure_openai/openai/deployments/gpt-4o/chat/completions", "azure_openai", "/openai/deployments/gpt-4o/chat/completions", true},
		{"/openai/deployments/gpt-4o/files", "azure_openai", "/openai/deployments/gpt-4o/files", false},
	}

	for _, tt := range tests {
		prov, upstreamPath, ok := DetectProvider(tt.path)
		if !ok {
			t.Errorf("DetectProvider(%q) ok = false, want true", tt.path)
			continue
		}
		if prov.Name != tt.wantProvider || upstreamPath != tt.wantPath {
			t.Errorf("DetectProvider(%q) = (%q, %q), want (%q, %q)",
				tt.path, prov.Name, upstreamPath, tt.wantProvider, tt.wantPath)
		}
		if got := IsInferenceRoute(prov, http.MethodPost, upstreamPath); got != tt.wantInfer {
			t.Errorf("IsInferenceRoute(%q, POST, %q) = %v, want %v",
				prov.Name, upstreamPath, got, tt.wantInfer)
		}
	}
}

func TestOpenAICompatibleKeylessAndKeyedAuth(t *testing.T) {
	control, _ := controlPlaneStub(t, map[string]map[string]string{
		// Tenant A has no stored keys for ollama/vllm (keyless local inference),
		// and a stored key for openai_compatible.
		"sk_agent_tenant_a": {
			"openai_compatible": "sk-compat-stored",
		},
	})
	upstream, seen := recordingUpstream(t)

	t.Setenv("ZENTINELLE_GATEWAY_CREDENTIAL", testGatewayCredential)
	t.Setenv("ZENTINELLE_URL", control.URL)
	t.Setenv("VLLM_BASE_URL", upstream.URL+"/")
	t.Setenv("OLLAMA_BASE_URL", upstream.URL)
	t.Setenv("OPENAI_COMPATIBLE_BASE_URL", upstream.URL)

	cfg, err := LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() error: %v", err)
	}
	gw := NewGateway(cfg)

	// 1. Keyless vLLM: succeeds without Authorization header, and scrubs client Authorization.
	w := proxyRequest(gw, "/proxy/vllm/chat/completions", "sk_agent_tenant_a", map[string]string{
		"Authorization": "Bearer client-spoofed",
	})
	if w.Code != http.StatusOK {
		t.Fatalf("vllm keyless status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	hdrs, _ := seen.last()
	if got := hdrs.Get("Authorization"); got != "" {
		t.Errorf("vllm keyless Authorization = %q, want empty (client header scrubbed)", got)
	}

	// 2. Keyless Ollama: succeeds without Authorization header.
	w = proxyRequest(gw, "/proxy/ollama/v1/embeddings", "sk_agent_tenant_a", nil)
	if w.Code != http.StatusOK {
		t.Fatalf("ollama keyless status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	hdrs, _ = seen.last()
	if got := hdrs.Get("Authorization"); got != "" {
		t.Errorf("ollama keyless Authorization = %q, want empty", got)
	}

	// 3. Keyed openai_compatible: injects stored Bearer key.
	w = proxyRequest(gw, "/proxy/openai_compatible/v1/responses", "sk_agent_tenant_a", map[string]string{
		"Authorization": "Bearer client-spoofed",
	})
	if w.Code != http.StatusOK {
		t.Fatalf("openai_compatible keyed status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	hdrs, _ = seen.last()
	if got := hdrs.Get("Authorization"); got != "Bearer sk-compat-stored" {
		t.Errorf("openai_compatible Authorization = %q, want Bearer sk-compat-stored", got)
	}
}

func TestAzureOpenAIEndpointAuthAndModelExtraction(t *testing.T) {
	var gotPolicyProvider, gotPolicyModel string
	control := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case strings.HasSuffix(r.URL.Path, "/evaluate"):
			var req map[string]any
			_ = json.NewDecoder(r.Body).Decode(&req)
			if ctx, ok := req["context"].(map[string]any); ok {
				gotPolicyProvider, _ = ctx["provider"].(string)
				gotPolicyModel, _ = ctx["model"].(string)
			}
			w.Write([]byte(`{"allowed":true,"reason":"ok"}`))
		case strings.HasSuffix(r.URL.Path, "/gateway/provider-key"):
			_ = json.NewEncoder(w).Encode(map[string]string{"provider": "azure_openai", "api_key": "az-stored-key"})
		default:
			w.WriteHeader(http.StatusAccepted)
		}
	}))
	t.Cleanup(control.Close)

	var gotPath, gotQuery string
	var gotHeaders http.Header
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		gotQuery = r.URL.RawQuery
		gotHeaders = r.Header.Clone()
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":10,"completion_tokens":5}}`))
	}))
	t.Cleanup(upstream.Close)

	t.Setenv("ZENTINELLE_GATEWAY_CREDENTIAL", testGatewayCredential)
	t.Setenv("ZENTINELLE_URL", control.URL)
	t.Setenv("AZURE_OPENAI_ENDPOINT", upstream.URL+"/")

	cfg, err := LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() error: %v", err)
	}
	gw := NewGateway(cfg)

	// Body omits "model" as Azure OpenAI SDKs do; deployment comes from the path.
	req := httptest.NewRequest(
		http.MethodPost,
		"/openai/deployments/my-gpt4o-deploy/chat/completions?api-version=2024-10-21",
		strings.NewReader(`{"messages":[{"role":"user","content":"hi"}]}`),
	)
	req.Header.Set("X-Zentinelle-Key", "sk_agent_tenant_a")
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("api-key", "client-spoofed-key")
	w := httptest.NewRecorder()
	gw.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("azure_openai status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	if gotPolicyProvider != "azure_openai" || gotPolicyModel != "my-gpt4o-deploy" {
		t.Errorf("policy saw provider=%q model=%q, want azure_openai / my-gpt4o-deploy", gotPolicyProvider, gotPolicyModel)
	}
	if gotPath != "/openai/deployments/my-gpt4o-deploy/chat/completions" || gotQuery != "api-version=2024-10-21" {
		t.Errorf("upstream path=%q query=%q", gotPath, gotQuery)
	}
	if got := gotHeaders.Get("api-key"); got != "az-stored-key" {
		t.Errorf("upstream api-key = %q, want az-stored-key", got)
	}

	// Path traversal on Azure deployment route must be refused.
	traversalReq := httptest.NewRequest(
		http.MethodPost,
		"/openai/deployments/cheap/../../files",
		strings.NewReader(`{}`),
	)
	traversalReq.Header.Set("X-Zentinelle-Key", "sk_agent_tenant_a")
	tw := httptest.NewRecorder()
	gw.ServeHTTP(tw, traversalReq)
	if tw.Code != http.StatusForbidden {
		t.Errorf("azure traversal status = %d, want 403", tw.Code)
	}
}

func TestAzureOpenAIWithoutEndpointReturns503(t *testing.T) {
	control, _ := controlPlaneStub(t, map[string]map[string]string{
		"sk_agent_tenant_a": {"azure_openai": "az-stored-key"},
	})
	gw := NewGateway(storedKeyConfig(control.URL))

	w := proxyRequest(gw, "/openai/deployments/gpt-4o/chat/completions", "sk_agent_tenant_a", nil)
	if w.Code != http.StatusServiceUnavailable {
		t.Fatalf("status = %d, want 503 when AZURE_OPENAI_ENDPOINT unset; body = %s", w.Code, w.Body.String())
	}
}

func TestParseUsageMapNewProviders(t *testing.T) {
	chatBody := []byte(`{
		"usage": {
			"prompt_tokens": 120,
			"completion_tokens": 45,
			"prompt_tokens_details": {"cached_tokens": 30}
		}
	}`)
	responsesBody := []byte(`{
		"usage": {
			"input_tokens": 200,
			"output_tokens": 60,
			"input_tokens_details": {"cached_tokens": 50}
		}
	}`)

	for _, provider := range []string{"azure_openai", "vllm", "ollama", "openai_compatible"} {
		u := ExtractUsage(chatBody, provider)
		if !u.Reported || u.PromptTokens != 120 || u.CompletionTokens != 45 || u.CacheReadTokens != 30 {
			t.Errorf("%s chat usage = %+v, want prompt=120 completion=45 cacheRead=30", provider, u)
		}
		ur := ExtractUsage(responsesBody, provider)
		if !ur.Reported || ur.PromptTokens != 200 || ur.CompletionTokens != 60 || ur.CacheReadTokens != 50 {
			t.Errorf("%s responses usage = %+v, want prompt=200 completion=60 cacheRead=50", provider, ur)
		}
	}
}
