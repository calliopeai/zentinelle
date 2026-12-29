package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestIsFailoverStatus(t *testing.T) {
	failoverCodes := []int{429, 502, 503, 504, 529}
	for _, code := range failoverCodes {
		if !isFailoverStatus(code) {
			t.Errorf("isFailoverStatus(%d) = false, want true", code)
		}
	}

	nonFailoverCodes := []int{200, 201, 400, 401, 403, 404, 422, 500}
	for _, code := range nonFailoverCodes {
		if isFailoverStatus(code) {
			t.Errorf("isFailoverStatus(%d) = true, want false", code)
		}
	}
}

func TestParseFailoverProviders(t *testing.T) {
	tests := []struct {
		name string
		raw  string
		want map[string][]string
	}{
		{
			name: "empty",
			raw:  "",
			want: map[string][]string{},
		},
		{
			name: "whitespace only",
			raw:  "   \t\n ",
			want: map[string][]string{},
		},
		{
			name: "json object",
			raw:  `{"OpenAI":["OpenRouter","Anthropic"],"ANTHROPIC":["aws_bedrock"]}`,
			want: map[string][]string{
				"openai":    {"openrouter", "anthropic"},
				"anthropic": {"bedrock"},
			},
		},
		{
			name: "json deduplicates and drops self",
			raw:  `{"openai":["openai","mistral","MISTRAL","deepseek",""]}`,
			want: map[string][]string{
				"openai": {"mistral", "deepseek"},
			},
		},
		{
			name: "comma separated with pipe fallbacks",
			raw:  "openai=openrouter|anthropic, anthropic=bedrock , Mistral=deepseek|openai",
			want: map[string][]string{
				"openai":    {"openrouter", "anthropic"},
				"anthropic": {"bedrock"},
				"mistral":   {"deepseek", "openai"},
			},
		},
		{
			name: "invalid json returns empty map",
			raw:  `{"openai": [invalid`,
			want: map[string][]string{},
		},
		{
			name: "invalid comma format skipped cleanly",
			raw:  "not-a-mapping,openai=mistral,badentry",
			want: map[string][]string{
				"openai": {"mistral"},
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := parseFailoverProviders(tt.raw)
			if !reflect.DeepEqual(got, tt.want) {
				t.Errorf("parseFailoverProviders(%q) = %#v, want %#v", tt.raw, got, tt.want)
			}
		})
	}
}

func TestNewProviderRoutesMistralDeepSeekVertex(t *testing.T) {
	tests := []struct {
		path         string
		wantProvider string
		wantPath     string
		wantInfer    bool
	}{
		{"/mistral/chat/completions", "mistral", "/v1/chat/completions", true},
		{"/mistral/v1/chat/completions", "mistral", "/v1/chat/completions", true},
		{"/mistral/v1/embeddings", "mistral", "/v1/embeddings", true},
		{"/mistral/v1/fim/completions", "mistral", "/v1/fim/completions", true},
		{"/proxy/mistral/chat/completions", "mistral", "/v1/chat/completions", true},
		{"/mistral/v1/models", "mistral", "/v1/models", false},
		{"/mistral/files", "mistral", "/v1/files", false},

		{"/deepseek/chat/completions", "deepseek", "/v1/chat/completions", true},
		{"/deepseek/v1/chat/completions", "deepseek", "/v1/chat/completions", true},
		{"/deepseek/v1/completions", "deepseek", "/v1/completions", true},
		{"/proxy/deepseek/chat/completions", "deepseek", "/v1/chat/completions", true},
		{"/deepseek/v1/models", "deepseek", "/v1/models", false},

		{"/vertex/v1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-pro:generateContent", "vertex", "/v1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-pro:generateContent", true},
		{"/vertex/v1beta1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-flash:streamGenerateContent", "vertex", "/v1beta1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-flash:streamGenerateContent", true},
		{"/proxy/vertex/v1/models/gemini-2.5-pro:generateContent", "vertex", "/v1/models/gemini-2.5-pro:generateContent", true},
		{"/proxy/vertex_ai/v1/models/gemini-2.5-pro:countTokens", "vertex", "/v1/models/gemini-2.5-pro:countTokens", true},
		{"/vertex/v1/projects/my-proj/locations/us-central1/datasets", "vertex", "/v1/projects/my-proj/locations/us-central1/datasets", false},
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

	// Vertex model extraction from path.
	vertexModel := extractModel(nil, "vertex", "/v1/projects/p/locations/us-central1/publishers/google/models/gemini-2.5-pro:generateContent")
	if vertexModel != "gemini-2.5-pro" {
		t.Errorf("extractModel(vertex) = %q, want gemini-2.5-pro", vertexModel)
	}
}

func TestLoadConfigNewProviderBaseURLsAndFailover(t *testing.T) {
	t.Setenv("ZENTINELLE_GATEWAY_CREDENTIAL", testGatewayCredential)
	t.Setenv("MISTRAL_BASE_URL", "https://mistral.internal.example/")
	t.Setenv("DEEPSEEK_BASE_URL", "https://deepseek.internal.example/")
	t.Setenv("VERTEX_BASE_URL", "https://europe-west4-aiplatform.googleapis.com/")
	t.Setenv("FAILOVER_PROVIDERS", `{"openai":["mistral","deepseek"]}`)

	cfg, err := LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() error: %v", err)
	}

	if got := cfg.BaseURLForProvider("mistral"); got != "https://mistral.internal.example" {
		t.Errorf("BaseURLForProvider(mistral) = %q, want https://mistral.internal.example", got)
	}
	if got := cfg.BaseURLForProvider("deepseek"); got != "https://deepseek.internal.example" {
		t.Errorf("BaseURLForProvider(deepseek) = %q, want https://deepseek.internal.example", got)
	}
	if got := cfg.BaseURLForProvider("vertex"); got != "https://europe-west4-aiplatform.googleapis.com" {
		t.Errorf("BaseURLForProvider(vertex) = %q, want https://europe-west4-aiplatform.googleapis.com", got)
	}

	wantFailover := map[string][]string{"openai": {"mistral", "deepseek"}}
	if !reflect.DeepEqual(cfg.FailoverProviders, wantFailover) {
		t.Errorf("FailoverProviders = %#v, want %#v", cfg.FailoverProviders, wantFailover)
	}
}

func TestExtractUsageMistralDeepSeekVertex(t *testing.T) {
	openaiBody := []byte(`{"usage":{"prompt_tokens":80,"completion_tokens":20,"prompt_tokens_details":{"cached_tokens":15}}}`)
	for _, provider := range []string{"mistral", "deepseek"} {
		u := ExtractUsage(openaiBody, provider)
		if !u.Reported || u.PromptTokens != 80 || u.CompletionTokens != 20 || u.CacheReadTokens != 15 {
			t.Errorf("ExtractUsage(%s) = %+v, want prompt=80 completion=20 cacheRead=15", provider, u)
		}
	}

	vertexBody := []byte(`{"usageMetadata":{"promptTokenCount":150,"candidatesTokenCount":40,"thoughtsTokenCount":10,"cachedContentTokenCount":25}}`)
	vu := ExtractUsage(vertexBody, "vertex")
	if !vu.Reported || vu.PromptTokens != 150 || vu.CompletionTokens != 50 || vu.CacheReadTokens != 25 {
		t.Errorf("ExtractUsage(vertex) = %+v, want prompt=150 completion=50 cacheRead=25", vu)
	}
}

func TestGatewayAutomaticFailoverOn429And503(t *testing.T) {
	for _, primaryCode := range []int{http.StatusTooManyRequests, http.StatusServiceUnavailable} {
		t.Run(http.StatusText(primaryCode), func(t *testing.T) {
			var primaryHits atomic.Int32
			var fallbackHits atomic.Int32
			var mu sync.Mutex
			var fallbackAuth, fallbackBody, meteredProvider string
			usageDone := make(chan struct{}, 1)

			primarySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				primaryHits.Add(1)
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(primaryCode)
				w.Write([]byte(`{"error":{"message":"rate limited or unavailable"}}`))
			}))
			defer primarySrv.Close()

			fallbackSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				fallbackHits.Add(1)
				raw, _ := io.ReadAll(r.Body)
				mu.Lock()
				fallbackAuth = r.Header.Get("Authorization")
				fallbackBody = string(raw)
				mu.Unlock()

				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(http.StatusOK)
				w.Write([]byte(`{"id":"cmpl-fallback","choices":[{"message":{"role":"assistant","content":"served by mistral"}}],"usage":{"prompt_tokens":12,"completion_tokens":6}}`))
			}))
			defer fallbackSrv.Close()

			policySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				switch {
				case strings.HasSuffix(r.URL.Path, "/evaluate"):
					w.Write([]byte(`{"allowed":true}`))
				case strings.HasSuffix(r.URL.Path, "/events"):
					var ev UsageEvent
					if err := json.NewDecoder(r.Body).Decode(&ev); err == nil && len(ev.Events) > 0 {
						if p, ok := ev.Events[0].Payload["provider"].(string); ok {
							mu.Lock()
							meteredProvider = p
							mu.Unlock()
							select {
							case usageDone <- struct{}{}:
							default:
							}
						}
					}
					w.WriteHeader(http.StatusAccepted)
				default:
					w.WriteHeader(http.StatusOK)
				}
			}))
			defer policySrv.Close()

			cfg := &Config{
				ZentinelleURL:        policySrv.URL,
				PolicyTimeout:        5 * time.Second,
				MaxResponseBytes:     1048576,
				AllowEnvProviderKeys: true,
				ProviderAPIKeys: map[string]string{
					"openai":  "sk-openai-primary",
					"mistral": "sk-mistral-fallback",
				},
				ProviderBaseURLs: map[string]string{
					"openai":  primarySrv.URL,
					"mistral": fallbackSrv.URL,
				},
				FailoverProviders: map[string][]string{
					// azure_openai has no base URL configured, so gateway should skip it and use mistral.
					"openai": {"azure_openai", "mistral"},
				},
			}
			gw := NewGateway(cfg)

			reqBody := `{"model":"gpt-4o","messages":[{"role":"user","content":"hello failover"}]}`
			req := httptest.NewRequest(http.MethodPost, "/v1/chat/completions", strings.NewReader(reqBody))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("X-Zentinelle-Key", "sk_agent_test")
			w := httptest.NewRecorder()

			gw.ServeHTTP(w, req)

			if w.Code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body = %s", w.Code, w.Body.String())
			}
			if got := w.Header().Get("X-Zentinelle-Failover"); got != "openai->mistral" {
				t.Errorf("X-Zentinelle-Failover = %q, want %q", got, "openai->mistral")
			}
			if !strings.Contains(w.Body.String(), "served by mistral") {
				t.Errorf("response body = %q, want fallback response content", w.Body.String())
			}
			if primaryHits.Load() != 1 || fallbackHits.Load() != 1 {
				t.Errorf("hits primary=%d fallback=%d, want 1 and 1", primaryHits.Load(), fallbackHits.Load())
			}

			mu.Lock()
			gotAuth, gotBody := fallbackAuth, fallbackBody
			mu.Unlock()
			if gotAuth != "Bearer sk-mistral-fallback" {
				t.Errorf("fallback Authorization = %q, want Bearer sk-mistral-fallback", gotAuth)
			}
			if gotBody != reqBody {
				t.Errorf("fallback request body = %q, want %q", gotBody, reqBody)
			}

			select {
			case <-usageDone:
			case <-time.After(2 * time.Second):
				t.Fatal("timed out waiting for async usage report")
			}
			mu.Lock()
			gotMetered := meteredProvider
			mu.Unlock()
			if gotMetered != "mistral" {
				t.Errorf("metered provider = %q, want mistral", gotMetered)
			}
		})
	}
}

func TestGatewayFailoverSingleHopOnly(t *testing.T) {
	var primaryHits atomic.Int32
	var fallbackHits atomic.Int32

	primarySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		primaryHits.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
		w.Write([]byte(`{"error":"primary down"}`))
	}))
	defer primarySrv.Close()

	fallbackSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fallbackHits.Add(1)
		w.WriteHeader(http.StatusTooManyRequests)
		w.Write([]byte(`{"error":"fallback rate limited"}`))
	}))
	defer fallbackSrv.Close()

	policySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if strings.HasSuffix(r.URL.Path, "/evaluate") {
			w.Write([]byte(`{"allowed":true}`))
			return
		}
		w.WriteHeader(http.StatusAccepted)
	}))
	defer policySrv.Close()

	cfg := &Config{
		ZentinelleURL:        policySrv.URL,
		PolicyTimeout:        5 * time.Second,
		MaxResponseBytes:     1048576,
		AllowEnvProviderKeys: true,
		ProviderAPIKeys: map[string]string{
			"openai":  "sk-openai",
			"mistral": "sk-mistral",
		},
		ProviderBaseURLs: map[string]string{
			"openai":  primarySrv.URL,
			"mistral": fallbackSrv.URL,
		},
		// Circular mapping must still terminate after 1 hop.
		FailoverProviders: map[string][]string{
			"openai":  {"mistral"},
			"mistral": {"openai"},
		},
	}
	gw := NewGateway(cfg)

	req := httptest.NewRequest(http.MethodPost, "/v1/chat/completions", strings.NewReader(`{"model":"gpt-4o","messages":[]}`))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Zentinelle-Key", "sk_agent_test")
	w := httptest.NewRecorder()

	gw.ServeHTTP(w, req)

	if w.Code != http.StatusTooManyRequests {
		t.Fatalf("status = %d, want 429 from fallback", w.Code)
	}
	if got := w.Header().Get("X-Zentinelle-Failover"); got != "openai->mistral" {
		t.Errorf("X-Zentinelle-Failover = %q, want openai->mistral", got)
	}
	if primaryHits.Load() != 1 || fallbackHits.Load() != 1 {
		t.Errorf("hits primary=%d fallback=%d, want 1 and 1 (no loop)", primaryHits.Load(), fallbackHits.Load())
	}
}
