package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestBedrockSigV4SigningAndScrubbing(t *testing.T) {
	iamJSON := `{"access_key_id":"AKIAEXAMPLEKEY","secret_access_key":"wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY","session_token":"AQoDYXdzEJr","region":"us-west-2"}`

	var gotPolicyModel, gotPolicyProvider string
	control := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasSuffix(r.URL.Path, "/evaluate"):
			var req map[string]any
			_ = json.NewDecoder(r.Body).Decode(&req)
			if ctx, ok := req["context"].(map[string]any); ok {
				gotPolicyProvider, _ = ctx["provider"].(string)
				gotPolicyModel, _ = ctx["model"].(string)
			}
			w.Header().Set("Content-Type", "application/json")
			w.Write([]byte(`{"allowed": true, "reason": "ok"}`))
		case strings.HasSuffix(r.URL.Path, "/gateway/provider-key"):
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]string{"provider": "bedrock", "api_key": iamJSON})
		case strings.HasSuffix(r.URL.Path, "/usage"):
			w.WriteHeader(http.StatusOK)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	t.Cleanup(control.Close)

	var gotPath, gotRawPath string
	var gotHeaders http.Header
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		gotRawPath = r.URL.EscapedPath()
		gotHeaders = r.Header.Clone()
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{
			"output": {"message": {"role": "assistant", "content": [{"text": "hello from ergo"}]}},
			"usage": {"inputTokens": 120, "outputTokens": 45, "cacheReadInputTokens": 80, "cacheWriteInputTokens": 20}
		}`))
	}))
	t.Cleanup(upstream.Close)
	pointProviderAt(t, "bedrock", upstream.URL)

	gw := NewGateway(storedKeyConfig(control.URL))

	req := httptest.NewRequest(
		http.MethodPost,
		"/proxy/bedrock/model/global.amazon.ergo-1.0/converse",
		strings.NewReader(`{"messages":[{"role":"user","content":[{"text":"hello"}]}]}`),
	)
	req.Header.Set("X-Zentinelle-Key", "sk_agent_tenant_a")
	req.Header.Set("Content-Type", "application/json")
	// Spoofed client AWS credentials must be scrubbed before signing.
	req.Header.Set("Authorization", "AWS4-HMAC-SHA256 Credential=SPOOFED/20260101/us-east-1/bedrock/aws4_request")
	req.Header.Set("X-Amz-Security-Token", "SPOOFED-TOKEN")
	req.Header.Set("X-Zentinelle-Bedrock-Region", "us-west-2")

	w := httptest.NewRecorder()
	gw.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	if gotPolicyProvider != "bedrock" || gotPolicyModel != "global.amazon.ergo-1.0" {
		t.Errorf("policy saw provider=%q model=%q, want bedrock / global.amazon.ergo-1.0", gotPolicyProvider, gotPolicyModel)
	}
	if gotPath != "/model/global.amazon.ergo-1.0/converse" || gotRawPath != "/model/global.amazon.ergo-1.0/converse" {
		t.Errorf("upstream path = %q (raw %q)", gotPath, gotRawPath)
	}
	auth := gotHeaders.Get("Authorization")
	if !strings.HasPrefix(auth, "AWS4-HMAC-SHA256 Credential=AKIAEXAMPLEKEY/") {
		t.Errorf("Authorization = %q, want SigV4 with stored AKIAEXAMPLEKEY", auth)
	}
	if !strings.Contains(auth, "/us-west-2/bedrock/aws4_request") {
		t.Errorf("Authorization scope missing us-west-2/bedrock: %q", auth)
	}
	if gotHeaders.Get("X-Amz-Security-Token") != "AQoDYXdzEJr" {
		t.Errorf("X-Amz-Security-Token = %q, want stored session token", gotHeaders.Get("X-Amz-Security-Token"))
	}
	if gotHeaders.Get("X-Amz-Date") == "" || gotHeaders.Get("X-Amz-Content-Sha256") == "" {
		t.Errorf("missing SigV4 date or payload hash headers: %v", gotHeaders)
	}
	if gotHeaders.Get("X-Zentinelle-Bedrock-Region") != "" {
		t.Errorf("X-Zentinelle-Bedrock-Region must not be forwarded upstream")
	}
}

func TestBedrockRejectsInvalidRegionHeader(t *testing.T) {
	control, _ := controlPlaneStub(t, map[string]map[string]string{
		"sk_agent_tenant_a": {"bedrock": "bedrock-api-key"},
	})
	gw := NewGateway(storedKeyConfig(control.URL))

	req := httptest.NewRequest(
		http.MethodPost,
		"/proxy/bedrock/model/global.amazon.ergo-1.0/converse",
		strings.NewReader(`{"messages":[{"role":"user","content":[{"text":"hi"}]}]}`),
	)
	req.Header.Set("X-Zentinelle-Key", "sk_agent_tenant_a")
	req.Header.Set("X-Zentinelle-Bedrock-Region", "evil.example.com#")

	w := httptest.NewRecorder()
	gw.ServeHTTP(w, req)

	if w.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400; body = %s", w.Code, w.Body.String())
	}
}

func TestBedrockRegionAndPathEncoding(t *testing.T) {
	if got := encodeBedrockModelPath("/model/us.anthropic.claude-sonnet-4-20250514-v1:0/converse"); got != "/model/us.anthropic.claude-sonnet-4-20250514-v1%3A0/converse" {
		t.Errorf("encodeBedrockModelPath = %q", got)
	}
	if got := encodeBedrockModelPath("/model/global.amazon.ergo-1.0/converse"); got != "/model/global.amazon.ergo-1.0/converse" {
		t.Errorf("encodeBedrockModelPath ergo = %q", got)
	}
	if got := bedrockUpstreamBaseURL(Provider{Name: "bedrock", BaseURL: bedrockDefaultBaseURL}, "us-west-2"); got != "https://bedrock-runtime.us-west-2.amazonaws.com" {
		t.Errorf("bedrockUpstreamBaseURL = %q", got)
	}

	// Deterministic SigV4 signature sanity check.
	body := []byte(`{"messages":[{"role":"user","content":[{"text":"ping"}]}]}`)
	req := httptest.NewRequest(http.MethodPost, "https://bedrock-runtime.us-east-1.amazonaws.com/model/global.amazon.ergo-1.0/converse", strings.NewReader(string(body)))
	req.Host = "bedrock-runtime.us-east-1.amazonaws.com"
	req.Header.Set("Content-Type", "application/json")
	creds := bedrockCredentials{
		AccessKeyID:     "AKIAIOSFODNN7EXAMPLE",
		SecretAccessKey: "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
	}
	ts := time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)
	if err := signBedrockSigV4(req, body, creds, "us-east-1", ts); err != nil {
		t.Fatalf("signBedrockSigV4 error: %v", err)
	}
	if req.Header.Get("X-Amz-Date") != "20261208T120000Z" {
		t.Errorf("X-Amz-Date = %q", req.Header.Get("X-Amz-Date"))
	}
	if !strings.Contains(req.Header.Get("Authorization"), "Credential=AKIAIOSFODNN7EXAMPLE/20261208/us-east-1/bedrock/aws4_request, SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, Signature=") {
		t.Errorf("unexpected Authorization: %q", req.Header.Get("Authorization"))
	}
}
