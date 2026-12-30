package main

import (
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestGatewayReadinessAndLivenessEndpoints(t *testing.T) {
	gw := NewGateway(&Config{GatewayCredential: testGatewayCredential})

	if gw.IsDraining() {
		t.Fatal("new gateway should not be draining")
	}

	assertStatus := func(method, path string, wantCode int, wantStatus string) {
		t.Helper()
		w := httptest.NewRecorder()
		gw.ServeHTTP(w, httptest.NewRequest(method, path, nil))
		if w.Code != wantCode {
			t.Fatalf("%s %s = %d, want %d (body=%s)", method, path, w.Code, wantCode, w.Body.String())
		}
		if wantStatus != "" {
			var payload map[string]interface{}
			if err := json.Unmarshal(w.Body.Bytes(), &payload); err != nil {
				t.Fatalf("%s %s invalid JSON %q: %v", method, path, w.Body.String(), err)
			}
			if got, _ := payload["status"].(string); got != wantStatus {
				t.Errorf("%s %s status = %q, want %q", method, path, got, wantStatus)
			}
		}
	}

	// Before draining: liveness and readiness endpoints all report healthy/ready.
	assertStatus(http.MethodGet, "/health", http.StatusOK, "ok")
	assertStatus(http.MethodGet, "/healthz", http.StatusOK, "ok")
	assertStatus(http.MethodGet, "/ready", http.StatusOK, "ready")
	assertStatus(http.MethodGet, "/readyz", http.StatusOK, "ready")
	assertStatus(http.MethodHead, "/readyz", http.StatusOK, "")
	assertStatus(http.MethodGet, "/health/ready", http.StatusOK, "ready")

	// Start draining: readiness immediately returns 503 while liveness stays 200.
	gw.StartDrain()
	if !gw.IsDraining() {
		t.Fatal("gateway should report draining after StartDrain()")
	}

	assertStatus(http.MethodGet, "/ready", http.StatusServiceUnavailable, "draining")
	assertStatus(http.MethodGet, "/readyz", http.StatusServiceUnavailable, "draining")
	assertStatus(http.MethodHead, "/readyz", http.StatusServiceUnavailable, "")
	assertStatus(http.MethodGet, "/health/ready", http.StatusServiceUnavailable, "draining")
	assertStatus(http.MethodGet, "/health", http.StatusOK, "ok")
	assertStatus(http.MethodGet, "/healthz", http.StatusOK, "ok")
}

func TestGatewayDrainConcurrentAccess(t *testing.T) {
	gw := NewGateway(&Config{GatewayCredential: testGatewayCredential})

	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := 0; j < 50; j++ {
				w := httptest.NewRecorder()
				gw.ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/readyz", nil))
				if w.Code != http.StatusOK && w.Code != http.StatusServiceUnavailable {
					t.Errorf("/readyz unexpected status %d", w.Code)
				}

				hw := httptest.NewRecorder()
				gw.ServeHTTP(hw, httptest.NewRequest(http.MethodGet, "/health", nil))
				if hw.Code != http.StatusOK {
					t.Errorf("/health unexpected status %d", hw.Code)
				}

				_ = gw.IsDraining()
			}
		}()
	}

	gw.StartDrain()
	wg.Wait()

	if !gw.IsDraining() {
		t.Error("expected gateway to remain draining after concurrent StartDrain")
	}
}

func TestGatewayInFlightProxyCompletesWhileDraining(t *testing.T) {
	upstreamStarted := make(chan struct{}, 1)
	releaseUpstream := make(chan struct{})

	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case upstreamStarted <- struct{}{}:
		default:
		}
		<-releaseUpstream
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		w.Write([]byte(`{"id":"chatcmpl-drain","choices":[{"message":{"role":"assistant","content":"drained cleanly"}}],"usage":{"prompt_tokens":5,"completion_tokens":3,"total_tokens":8}}`))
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
		ZentinelleURL:        policySrv.URL,
		PolicyTimeout:        5 * time.Second,
		MaxResponseBytes:     1048576,
		AllowEnvProviderKeys: true,
		ProviderAPIKeys:      map[string]string{"openai": "sk-test-openai"},
		ProviderBaseURLs:     map[string]string{"openai": upstream.URL},
		ShutdownDelay:        0,
		DrainTimeout:         5 * time.Second,
	}
	gw := NewGateway(cfg)

	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := &http.Server{Handler: gw}
	go server.Serve(ln)
	defer server.Close()

	type proxyResult struct {
		status int
		body   string
		err    error
	}
	resCh := make(chan proxyResult, 1)
	go func() {
		reqBody := `{"model":"gpt-4o-mini","messages":[{"role":"user","content":"hello"}]}`
		req, err := http.NewRequest(http.MethodPost, "http://"+ln.Addr().String()+"/v1/chat/completions", strings.NewReader(reqBody))
		if err != nil {
			resCh <- proxyResult{err: err}
			return
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Zentinelle-Key", "sk_agent_drain_test")

		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			resCh <- proxyResult{err: err}
			return
		}
		defer resp.Body.Close()
		raw, readErr := io.ReadAll(resp.Body)
		resCh <- proxyResult{status: resp.StatusCode, body: string(raw), err: readErr}
	}()

	select {
	case <-upstreamStarted:
	case <-time.After(3 * time.Second):
		close(releaseUpstream)
		t.Fatal("timed out waiting for in-flight proxy request to reach upstream")
	}

	drainDone := make(chan bool, 1)
	go func() {
		drainDone <- gw.drain(server)
	}()

	deadline := time.Now().Add(2 * time.Second)
	for !gw.IsDraining() && time.Now().Before(deadline) {
		time.Sleep(5 * time.Millisecond)
	}
	if !gw.IsDraining() {
		close(releaseUpstream)
		t.Fatal("gateway did not enter draining state")
	}

	// While draining with an in-flight proxy request: /readyz is 503 and /health is 200.
	rw := httptest.NewRecorder()
	gw.ServeHTTP(rw, httptest.NewRequest(http.MethodGet, "/readyz", nil))
	if rw.Code != http.StatusServiceUnavailable {
		t.Errorf("/readyz = %d while draining, want 503", rw.Code)
	}
	hw := httptest.NewRecorder()
	gw.ServeHTTP(hw, httptest.NewRequest(http.MethodGet, "/health", nil))
	if hw.Code != http.StatusOK {
		t.Errorf("/health = %d while draining, want 200", hw.Code)
	}

	// Release upstream so the in-flight request completes.
	close(releaseUpstream)

	res := <-resCh
	if res.err != nil {
		t.Fatalf("in-flight proxy request failed during drain: %v", res.err)
	}
	if res.status != http.StatusOK {
		t.Fatalf("in-flight proxy status = %d, want 200 (body=%s)", res.status, res.body)
	}
	if !strings.Contains(res.body, "drained cleanly") {
		t.Errorf("in-flight proxy body = %q, want response from upstream", res.body)
	}

	select {
	case clean := <-drainDone:
		if !clean {
			t.Error("drain reported unclean shutdown despite in-flight request completing in time")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("timed out waiting for drain to complete")
	}
}

func TestLoadConfigGatewayDrainAliases(t *testing.T) {
	t.Setenv("ZENTINELLE_GATEWAY_CREDENTIAL", testGatewayCredential)
	t.Setenv("SHUTDOWN_DELAY_SECONDS", "")
	t.Setenv("DRAIN_TIMEOUT_SECONDS", "")
	t.Setenv("GATEWAY_DRAIN_DELAY_SECONDS", "7")
	t.Setenv("GATEWAY_SHUTDOWN_TIMEOUT_SECONDS", "30")

	cfg, err := LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() returned error: %v", err)
	}
	if cfg.ShutdownDelay != 7*time.Second {
		t.Errorf("ShutdownDelay = %v, want 7s", cfg.ShutdownDelay)
	}
	if cfg.DrainTimeout != 30*time.Second {
		t.Errorf("DrainTimeout = %v, want 30s", cfg.DrainTimeout)
	}

	// Primary env vars take precedence when both are set.
	t.Setenv("SHUTDOWN_DELAY_SECONDS", "3")
	t.Setenv("DRAIN_TIMEOUT_SECONDS", "15")
	cfg, err = LoadConfig()
	if err != nil {
		t.Fatalf("LoadConfig() with primary overrides returned error: %v", err)
	}
	if cfg.ShutdownDelay != 3*time.Second || cfg.DrainTimeout != 15*time.Second {
		t.Errorf("got ShutdownDelay=%v DrainTimeout=%v, want 3s and 15s", cfg.ShutdownDelay, cfg.DrainTimeout)
	}

	// Invalid alias values are rejected with the alias name in the error.
	t.Setenv("SHUTDOWN_DELAY_SECONDS", "")
	t.Setenv("GATEWAY_DRAIN_DELAY_SECONDS", "-5")
	if _, err := LoadConfig(); err == nil || !strings.Contains(err.Error(), "GATEWAY_DRAIN_DELAY_SECONDS") {
		t.Errorf("expected error naming GATEWAY_DRAIN_DELAY_SECONDS, got %v", err)
	}
}
