package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestRewriteRequestModel(t *testing.T) {
	t.Run("rewrites model and preserves extra keys", func(t *testing.T) {
		body := []byte(`{"model":"gpt-4o","max_tokens":512,"temperature":0.2,"messages":[{"role":"user","content":"hi"}]}`)
		newBody, orig, rewritten := rewriteRequestModel(body, "gpt-4o-mini")
		if !rewritten {
			t.Fatalf("expected rewritten=true")
		}
		if orig != "gpt-4o" {
			t.Errorf("orig = %q, want %q", orig, "gpt-4o")
		}

		var parsed map[string]interface{}
		if err := json.Unmarshal(newBody, &parsed); err != nil {
			t.Fatalf("failed to unmarshal rewritten body: %v", err)
		}
		if parsed["model"] != "gpt-4o-mini" {
			t.Errorf("model = %v, want %q", parsed["model"], "gpt-4o-mini")
		}
		if parsed["max_tokens"] != float64(512) {
			t.Errorf("max_tokens = %v, want 512", parsed["max_tokens"])
		}
		if parsed["temperature"] != 0.2 {
			t.Errorf("temperature = %v, want 0.2", parsed["temperature"])
		}
		msgs, ok := parsed["messages"].([]interface{})
		if !ok || len(msgs) != 1 {
			t.Errorf("messages not preserved: %v", parsed["messages"])
		}
	})

	t.Run("no-op when target matches current model", func(t *testing.T) {
		body := []byte(`{"model":"gpt-4o-mini","messages":[]}`)
		newBody, orig, rewritten := rewriteRequestModel(body, "gpt-4o-mini")
		if rewritten {
			t.Fatalf("expected rewritten=false when model already matches")
		}
		if orig != "gpt-4o-mini" {
			t.Errorf("orig = %q, want %q", orig, "gpt-4o-mini")
		}
		if string(newBody) != string(body) {
			t.Errorf("body modified on no-op: got %s", string(newBody))
		}
	})

	t.Run("no-op when target is empty", func(t *testing.T) {
		body := []byte(`{"model":"gpt-4o"}`)
		newBody, _, rewritten := rewriteRequestModel(body, "")
		if rewritten {
			t.Fatalf("expected rewritten=false for empty target")
		}
		if string(newBody) != string(body) {
			t.Errorf("body modified on empty target")
		}
	})

	t.Run("no-op on non-JSON body", func(t *testing.T) {
		body := []byte(`not valid json`)
		newBody, orig, rewritten := rewriteRequestModel(body, "gpt-4o-mini")
		if rewritten || orig != "" {
			t.Fatalf("expected rewritten=false, orig='', got rewritten=%v orig=%q", rewritten, orig)
		}
		if string(newBody) != string(body) {
			t.Errorf("body modified on non-JSON input")
		}
	})
}

func TestInjectAnthropicPromptCache(t *testing.T) {
	t.Run("string system >= minChars converted to ephemeral block", func(t *testing.T) {
		largeSys := strings.Repeat("a", 200)
		body, _ := json.Marshal(map[string]interface{}{
			"model":      "claude-sonnet-4-20250514",
			"max_tokens": 100,
			"system":     largeSys,
			"messages":   []map[string]string{{"role": "user", "content": "hello"}},
		})

		newBody, injected := injectAnthropicPromptCache(body, 100)
		if !injected {
			t.Fatalf("expected injected=true")
		}

		var parsed map[string]interface{}
		if err := json.Unmarshal(newBody, &parsed); err != nil {
			t.Fatalf("unmarshal failed: %v", err)
		}
		blocks, ok := parsed["system"].([]interface{})
		if !ok || len(blocks) != 1 {
			t.Fatalf("expected 1 system block, got %T %v", parsed["system"], parsed["system"])
		}
		blk := blocks[0].(map[string]interface{})
		if blk["type"] != "text" || blk["text"] != largeSys {
			t.Errorf("unexpected block content: %v", blk)
		}
		cc, ok := blk["cache_control"].(map[string]interface{})
		if !ok || cc["type"] != "ephemeral" {
			t.Errorf("expected ephemeral cache_control, got %v", blk["cache_control"])
		}
	})

	t.Run("block array system >= minChars injects on last text block", func(t *testing.T) {
		body, _ := json.Marshal(map[string]interface{}{
			"model": "claude-sonnet-4-20250514",
			"system": []map[string]interface{}{
				{"type": "text", "text": strings.Repeat("x", 60)},
				{"type": "text", "text": strings.Repeat("y", 60)},
			},
			"messages": []map[string]string{{"role": "user", "content": "hi"}},
		})

		newBody, injected := injectAnthropicPromptCache(body, 100)
		if !injected {
			t.Fatalf("expected injected=true")
		}

		var parsed map[string]interface{}
		if err := json.Unmarshal(newBody, &parsed); err != nil {
			t.Fatalf("unmarshal failed: %v", err)
		}
		blocks := parsed["system"].([]interface{})
		first := blocks[0].(map[string]interface{})
		last := blocks[1].(map[string]interface{})
		if _, exists := first["cache_control"]; exists {
			t.Errorf("first block should not have cache_control")
		}
		cc, ok := last["cache_control"].(map[string]interface{})
		if !ok || cc["type"] != "ephemeral" {
			t.Errorf("last block missing ephemeral cache_control: %v", last)
		}
	})

	t.Run("tools array >= minChars injects on last tool", func(t *testing.T) {
		body, _ := json.Marshal(map[string]interface{}{
			"model": "claude-sonnet-4-20250514",
			"tools": []map[string]interface{}{
				{"name": "tool_a", "description": strings.Repeat("d", 80), "input_schema": map[string]string{"type": "object"}},
				{"name": "tool_b", "description": strings.Repeat("e", 80), "input_schema": map[string]string{"type": "object"}},
			},
			"messages": []map[string]string{{"role": "user", "content": "hi"}},
		})

		newBody, injected := injectAnthropicPromptCache(body, 100)
		if !injected {
			t.Fatalf("expected injected=true")
		}

		var parsed map[string]interface{}
		if err := json.Unmarshal(newBody, &parsed); err != nil {
			t.Fatalf("unmarshal failed: %v", err)
		}
		tools := parsed["tools"].([]interface{})
		first := tools[0].(map[string]interface{})
		last := tools[1].(map[string]interface{})
		if _, exists := first["cache_control"]; exists {
			t.Errorf("first tool should not have cache_control")
		}
		cc, ok := last["cache_control"].(map[string]interface{})
		if !ok || cc["type"] != "ephemeral" {
			t.Errorf("last tool missing ephemeral cache_control: %v", last)
		}
	})

	t.Run("skips when below minChars", func(t *testing.T) {
		body := []byte(`{"model":"claude-sonnet-4-20250514","system":"short prompt","tools":[{"name":"t"}],"messages":[]}`)
		newBody, injected := injectAnthropicPromptCache(body, 4096)
		if injected {
			t.Fatalf("expected injected=false below minChars")
		}
		if string(newBody) != string(body) {
			t.Errorf("body should remain unchanged")
		}
	})

	t.Run("skips when cache_control already present", func(t *testing.T) {
		body, _ := json.Marshal(map[string]interface{}{
			"model": "claude-sonnet-4-20250514",
			"system": []map[string]interface{}{
				{"type": "text", "text": strings.Repeat("a", 200), "cache_control": map[string]string{"type": "ephemeral"}},
			},
			"tools": []map[string]interface{}{
				{"name": "tool_a", "description": strings.Repeat("b", 200), "cache_control": map[string]string{"type": "ephemeral"}},
			},
			"messages": []map[string]string{{"role": "user", "content": "hi"}},
		})

		newBody, injected := injectAnthropicPromptCache(body, 50)
		if injected {
			t.Fatalf("expected injected=false when cache_control already present")
		}
		if string(newBody) != string(body) {
			t.Errorf("body should remain unchanged")
		}
	})
}

func TestPolicyDowngradeModelParsing(t *testing.T) {
	cases := []struct {
		name     string
		response string
		want     string
	}{
		{
			name:     "top-level downgrade_model",
			response: `{"allowed":true,"downgrade_model":"gpt-4o-mini"}`,
			want:     "gpt-4o-mini",
		},
		{
			name:     "effective_config downgrade_model",
			response: `{"allowed":true,"effective_config":{"downgrade_model":"claude-3-5-haiku-20241022"}}`,
			want:     "claude-3-5-haiku-20241022",
		},
		{
			name:     "context downgrade_model",
			response: `{"allowed":true,"context":{"downgrade_model":"gemini-2.0-flash"}}`,
			want:     "gemini-2.0-flash",
		},
		{
			name:     "no downgrade_model",
			response: `{"allowed":true}`,
			want:     "",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				w.Write([]byte(tc.response))
			}))
			defer srv.Close()

			cfg := &Config{ZentinelleURL: srv.URL, PolicyTimeout: 5 * time.Second}
			res := CheckPolicy(context.Background(), cfg, "sk_agent_test", "openai", "gpt-4o")
			if !res.Allowed {
				t.Fatalf("expected Allowed=true, got false (%s)", res.Reason)
			}
			if res.DowngradeModel != tc.want {
				t.Errorf("DowngradeModel = %q, want %q", res.DowngradeModel, tc.want)
			}
		})
	}
}

func TestLoadConfigAutoPromptCache(t *testing.T) {
	t.Setenv("ZENTINELLE_GATEWAY_CREDENTIAL", testGatewayCredential)
	t.Setenv("AUTO_PROMPT_CACHE", "")
	t.Setenv("AUTO_PROMPT_CACHE_MIN_CHARS", "")

	cfg, err := LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() error: %v", err)
	}
	if cfg.AutoPromptCache {
		t.Errorf("AutoPromptCache default = true, want false")
	}
	if cfg.AutoPromptCacheMinChars != 4096 {
		t.Errorf("AutoPromptCacheMinChars default = %d, want 4096", cfg.AutoPromptCacheMinChars)
	}

	t.Setenv("AUTO_PROMPT_CACHE", "true")
	t.Setenv("AUTO_PROMPT_CACHE_MIN_CHARS", "8192")
	cfg, err = LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() with env error: %v", err)
	}
	if !cfg.AutoPromptCache {
		t.Errorf("AutoPromptCache = false, want true")
	}
	if cfg.AutoPromptCacheMinChars != 8192 {
		t.Errorf("AutoPromptCacheMinChars = %d, want 8192", cfg.AutoPromptCacheMinChars)
	}
}

func TestGatewayModelDowngradeEndToEnd(t *testing.T) {
	var mu sync.Mutex
	var upstreamModel string
	var upstreamContentLength int64
	var upstreamBodyLen int

	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		var parsed map[string]interface{}
		json.Unmarshal(raw, &parsed)

		mu.Lock()
		upstreamModel, _ = parsed["model"].(string)
		upstreamContentLength = r.ContentLength
		upstreamBodyLen = len(raw)
		mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"id":"chatcmpl-1","choices":[{"message":{"role":"assistant","content":"ok"}}],"usage":{"prompt_tokens":10,"completion_tokens":5}}`))
	}))
	defer upstream.Close()

	policySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if strings.HasSuffix(r.URL.Path, "/evaluate") {
			w.Write([]byte(`{"allowed":true,"effective_config":{"downgrade_model":"gpt-4o-mini"}}`))
			return
		}
		w.Write([]byte(`{"ok":true}`))
	}))
	defer policySrv.Close()

	cfg := &Config{
		ZentinelleURL:        policySrv.URL,
		PolicyTimeout:        5 * time.Second,
		MaxResponseBytes:     1048576,
		AllowEnvProviderKeys: true,
		ProviderAPIKeys:      map[string]string{"openai": "sk-test-openai"},
		ProviderBaseURLs:     map[string]string{"openai": upstream.URL},
	}
	gw := NewGateway(cfg)

	reqBody := `{"model":"gpt-4o","messages":[{"role":"user","content":"hello"}]}`
	req := httptest.NewRequest(http.MethodPost, "/v1/chat/completions", strings.NewReader(reqBody))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Content-Length", strconv.Itoa(len(reqBody)))
	req.Header.Set("X-Zentinelle-Key", "sk_agent_test")
	w := httptest.NewRecorder()

	gw.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	if got := w.Header().Get("X-Zentinelle-Model-Downgraded"); got != "gpt-4o->gpt-4o-mini" {
		t.Errorf("X-Zentinelle-Model-Downgraded = %q, want %q", got, "gpt-4o->gpt-4o-mini")
	}

	mu.Lock()
	defer mu.Unlock()
	if upstreamModel != "gpt-4o-mini" {
		t.Errorf("upstream received model = %q, want %q", upstreamModel, "gpt-4o-mini")
	}
	if upstreamContentLength != int64(upstreamBodyLen) {
		t.Errorf("upstream Content-Length = %d, want actual body len %d", upstreamContentLength, upstreamBodyLen)
	}
}

func TestGatewayAutoPromptCacheEndToEnd(t *testing.T) {
	var mu sync.Mutex
	var upstreamPayload map[string]interface{}
	var upstreamContentLength int64
	var upstreamBodyLen int

	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		var parsed map[string]interface{}
		json.Unmarshal(raw, &parsed)

		mu.Lock()
		upstreamPayload = parsed
		upstreamContentLength = r.ContentLength
		upstreamBodyLen = len(raw)
		mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"id":"msg_1","type":"message","content":[{"type":"text","text":"ok"}],"usage":{"input_tokens":100,"output_tokens":10}}`))
	}))
	defer upstream.Close()

	policySrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if strings.HasSuffix(r.URL.Path, "/evaluate") {
			w.Write([]byte(`{"allowed":true}`))
			return
		}
		w.Write([]byte(`{"ok":true}`))
	}))
	defer policySrv.Close()

	cfg := &Config{
		ZentinelleURL:           policySrv.URL,
		PolicyTimeout:           5 * time.Second,
		MaxResponseBytes:        1048576,
		AllowEnvProviderKeys:    true,
		ProviderAPIKeys:         map[string]string{"anthropic": "sk-ant-test"},
		ProviderBaseURLs:        map[string]string{"anthropic": upstream.URL},
		AutoPromptCache:         true,
		AutoPromptCacheMinChars: 128,
	}
	gw := NewGateway(cfg)

	reqBytes, _ := json.Marshal(map[string]interface{}{
		"model":      "claude-sonnet-4-20250514",
		"max_tokens": 64,
		"system":     strings.Repeat("You are a helpful enterprise assistant. ", 10),
		"messages":   []map[string]string{{"role": "user", "content": "summarize"}},
	})
	req := httptest.NewRequest(http.MethodPost, "/v1/messages", strings.NewReader(string(reqBytes)))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Content-Length", strconv.Itoa(len(reqBytes)))
	req.Header.Set("X-Zentinelle-Key", "sk_agent_test")
	w := httptest.NewRecorder()

	gw.ServeHTTP(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body = %s", w.Code, w.Body.String())
	}
	if got := w.Header().Get("X-Zentinelle-Prompt-Cache-Injected"); got != "true" {
		t.Errorf("X-Zentinelle-Prompt-Cache-Injected = %q, want %q", got, "true")
	}

	mu.Lock()
	defer mu.Unlock()
	sysBlocks, ok := upstreamPayload["system"].([]interface{})
	if !ok || len(sysBlocks) != 1 {
		t.Fatalf("expected injected system block array, got %T %v", upstreamPayload["system"], upstreamPayload["system"])
	}
	blk := sysBlocks[0].(map[string]interface{})
	cc, ok := blk["cache_control"].(map[string]interface{})
	if !ok || cc["type"] != "ephemeral" {
		t.Errorf("expected ephemeral cache_control on upstream system block, got %v", blk["cache_control"])
	}
	if upstreamContentLength != int64(upstreamBodyLen) {
		t.Errorf("upstream Content-Length = %d, want actual body len %d", upstreamContentLength, upstreamBodyLen)
	}
}
