package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Config holds all gateway configuration loaded from environment variables.
type Config struct {
	Port          string
	ZentinelleURL string

	// Keys by provider name, from PROVIDER_KEY_<NAME>. A map rather than a
	// field per provider: three fixed fields meant a fourth provider — Vertex,
	// Azure OpenAI, Mistral, an on-prem endpoint — needed a code change and a
	// rebuild to configure, in a service whose provider table is otherwise
	// data (#226).
	//
	// Used only when AllowEnvProviderKeys is set, and only for a tenant with
	// no key stored in Zentinelle (#380).
	ProviderAPIKeys map[string]string

	// ProviderBaseURLs overrides upstream base URLs per provider name, loaded
	// from provider-specific environment variables (VLLM_BASE_URL,
	// OLLAMA_BASE_URL, OPENAI_COMPATIBLE_BASE_URL, AZURE_OPENAI_ENDPOINT,
	// MISTRAL_BASE_URL, DEEPSEEK_BASE_URL, VERTEX_BASE_URL).
	ProviderBaseURLs map[string]string

	// FailoverProviders maps a primary provider name to an ordered list of
	// fallback provider names used when the primary returns a transient
	// failover status (429, 502, 503, 504, 529) (#595): FAILOVER_PROVIDERS.
	FailoverProviders map[string][]string

	// MCPUpstreams maps MCP server names to their upstream JSON-RPC endpoint
	// URLs, loaded from MCP_UPSTREAMS (JSON object or comma-separated name=url
	// pairs) (#580).
	MCPUpstreams map[string]string

	// MCPStrictDigestPin rejects tools/list responses with HTTP 403 / JSON-RPC
	// error -32004 when a server's canonicalized tool manifest SHA-256 digest
	// changes after being pinned: MCP_STRICT_DIGEST_PIN, false by default.
	MCPStrictDigestPin bool

	// AutoPromptCache automatically injects Anthropic prompt-caching
	// cache_control breakpoints on large system prompts and tool definitions
	// (#595): AUTO_PROMPT_CACHE, false by default.
	AutoPromptCache bool

	// AutoPromptCacheMinChars is the minimum character length for a system
	// prompt or serialized tools array to receive automatic prompt-cache
	// injection (#595): AUTO_PROMPT_CACHE_MIN_CHARS, 4096 by default.
	AutoPromptCacheMinChars int

	// AllowEnvProviderKeys lets ProviderAPIKeys serve a request whose tenant
	// has no stored key. Single-tenant only: an env key is one account's key,
	// and every tenant without a stored key would be served on it.
	// Deprecated: per-tenant stored keys replace it.
	AllowEnvProviderKeys bool

	// GatewayCredential is this gateway's own registered credential
	// (sk_gateway_...), presented with the agent key to read that agent's
	// tenant's stored provider key (#380). Zentinelle releases a key only for
	// the tenants this gateway is registered for. It is
	// ZENTINELLE_GATEWAY_CREDENTIAL, or else the contents of
	// GatewayCredentialFile. Empty disables the lookup, which leaves only the
	// env fallback.
	GatewayCredential string

	// GatewayCredentialFile is where the credential is read from when
	// ZENTINELLE_GATEWAY_CREDENTIAL is unset: ZENTINELLE_GATEWAY_CREDENTIAL_FILE,
	// by default /var/run/zentinelle/gateway-credential. It is read again when
	// the backend refuses the credential, so a rotated one needs no restart.
	// Empty when the credential came from the environment, or nothing is
	// mounted there.
	GatewayCredentialFile string

	// Which tenant and cluster this gateway speaks for, sent on every call to
	// Zentinelle. In the cluster-local pattern one Zentinelle serves many
	// clusters, and without these its events, evaluations and logs cannot be
	// told apart (#227). Empty when the deployment does not use it, in which
	// case no header is sent at all.
	TenantID  string
	ClusterID string

	// HeartbeatInterval is how often the gateway reports on its cluster to
	// Zentinelle (#391) until an answer names the interval Zentinelle wants:
	// HEARTBEAT_INTERVAL_SECONDS, 60 by default. Zero turns heartbeats off.
	HeartbeatInterval time.Duration

	// Instance names this replica in its heartbeat, so Zentinelle adds up the
	// counters of a cluster's replicas instead of keeping the latest one's
	// (#398): the host name, which in Kubernetes is the pod name.
	Instance string

	// ControlPlaneURL is the Astrolift control plane an agent's heartbeat and
	// events are passed straight through to (#445), so they do not depend on
	// Zentinelle answering: ASTROLIFT_CONTROL_PLANE_URL, scheme and host only.
	// Empty turns the passthrough off.
	ControlPlaneURL string

	FailOpen         bool
	PolicyTimeout    time.Duration
	MaxResponseBytes int64

	// ShutdownDelay is how long a replica keeps serving after SIGTERM with
	// /ready failing, so the load balancer or the endpoints controller stops
	// sending it new requests before its listener closes:
	// SHUTDOWN_DELAY_SECONDS, 5 by default.
	ShutdownDelay time.Duration

	// DrainTimeout is how long requests already in flight, streams included,
	// get to finish after that before their connections are closed:
	// DRAIN_TIMEOUT_SECONDS, 20 by default. The delay, the drain and the
	// usage flush after it (usageFlushTimeout) must fit the orchestrator's
	// stop timeout, or the process is killed with reports unsent.
	DrainTimeout time.Duration

	// MetricsEMFInterval is how often the gateway writes the numbers a
	// scaler reads as a CloudWatch embedded metric format log line, for ECS
	// where nothing scrapes /metrics: METRICS_EMF_INTERVAL_SECONDS, 0 (off)
	// by default. MetricsEMFNamespace is the CloudWatch namespace they land
	// in: METRICS_EMF_NAMESPACE, Zentinelle/Gateway by default.
	MetricsEMFInterval  time.Duration
	MetricsEMFNamespace string
}

// LoadConfig reads configuration from environment variables with sensible defaults.
func LoadConfig() (*Config, error) {
	port := envOr("GATEWAY_PORT", "8742")
	zentinelleURL := strings.TrimRight(envOr("ZENTINELLE_URL", "http://localhost:8080"), "/")

	failOpen := false
	if v := os.Getenv("FAIL_OPEN"); v != "" {
		parsed, err := strconv.ParseBool(v)
		if err != nil {
			return nil, fmt.Errorf("invalid FAIL_OPEN value %q: %w", v, err)
		}
		if parsed {
			return nil, fmt.Errorf("FAIL_OPEN=true is unsupported: the policy service also authenticates gateway keys")
		}
		failOpen = parsed
	}

	policyTimeoutMs := 2000
	if v := os.Getenv("POLICY_TIMEOUT_MS"); v != "" {
		parsed, err := strconv.Atoi(v)
		if err != nil || parsed < 0 {
			return nil, fmt.Errorf("invalid POLICY_TIMEOUT_MS value %q", v)
		}
		policyTimeoutMs = parsed
	}

	maxBytes := int64(52428800) // 50MB
	if v := os.Getenv("MAX_RESPONSE_BYTES"); v != "" {
		parsed, err := strconv.ParseInt(v, 10, 64)
		if err != nil || parsed < 0 {
			return nil, fmt.Errorf("invalid MAX_RESPONSE_BYTES value %q", v)
		}
		maxBytes = parsed
	}

	heartbeatInterval := defaultHeartbeatInterval
	if v := os.Getenv("HEARTBEAT_INTERVAL_SECONDS"); v != "" {
		least, most := int(minHeartbeatInterval/time.Second), int(maxHeartbeatInterval/time.Second)
		seconds, err := strconv.Atoi(v)
		if err != nil || (seconds != 0 && (seconds < least || seconds > most)) {
			return nil, fmt.Errorf("invalid HEARTBEAT_INTERVAL_SECONDS value %q: 0 turns heartbeats off, otherwise %d to %d",
				v, least, most)
		}
		heartbeatInterval = time.Duration(seconds) * time.Second
	}

	// An unknown host name leaves the instance empty: Zentinelle counts the
	// gateway as one replica, as before.
	instance, _ := os.Hostname()

	controlPlaneURL := ""
	if v := os.Getenv("ASTROLIFT_CONTROL_PLANE_URL"); v != "" {
		parsed, err := parseControlPlaneURL(v)
		if err != nil {
			return nil, err
		}
		controlPlaneURL = parsed
	}

	shutdownDelay, err := envSecondsAlias("SHUTDOWN_DELAY_SECONDS", "GATEWAY_DRAIN_DELAY_SECONDS", 5, 0, 300)
	if err != nil {
		return nil, err
	}
	drainTimeout, err := envSecondsAlias("DRAIN_TIMEOUT_SECONDS", "GATEWAY_SHUTDOWN_TIMEOUT_SECONDS", 20, 1, 3600)
	if err != nil {
		return nil, err
	}
	emfInterval, err := envSeconds("METRICS_EMF_INTERVAL_SECONDS", 0, 0, 3600)
	if err != nil {
		return nil, err
	}

	allowEnvKeys := false
	if v := os.Getenv("ALLOW_ENV_PROVIDER_KEYS"); v != "" {
		parsed, err := strconv.ParseBool(v)
		if err != nil {
			return nil, fmt.Errorf("invalid ALLOW_ENV_PROVIDER_KEYS value %q: %w", v, err)
		}
		allowEnvKeys = parsed
	}

	gatewayCredential := os.Getenv("ZENTINELLE_GATEWAY_CREDENTIAL")
	gatewayCredentialFile := ""
	if gatewayCredential != "" {
		if !validGatewayCredential(gatewayCredential) {
			return nil, fmt.Errorf("ZENTINELLE_GATEWAY_CREDENTIAL is not a gateway credential (%s...); "+
				"mint one with manage.py gateway_credential", gatewayCredentialPrefix)
		}
	} else {
		gatewayCredentialFile = defaultGatewayCredentialFile
		if v, set := os.LookupEnv("ZENTINELLE_GATEWAY_CREDENTIAL_FILE"); set {
			gatewayCredentialFile = v
		}
		// A file in a directory that does not exist is not coming: nothing is
		// mounted there, so there is nothing to wait for or read again.
		if gatewayCredentialFile != "" && !isDir(filepath.Dir(gatewayCredentialFile)) {
			gatewayCredentialFile = ""
		}
		if gatewayCredentialFile != "" {
			credential, err := waitForGatewayCredential(gatewayCredentialFile, gatewayCredentialWait, gatewayCredentialPoll)
			if err != nil {
				return nil, err
			}
			gatewayCredential = credential
		}
	}

	providerKeys := loadProviderKeys(os.Environ())
	providerBaseURLs := loadProviderBaseURLs()
	failoverProviders := parseFailoverProviders(os.Getenv("FAILOVER_PROVIDERS"))

	mcpUpstreams, err := parseMCPUpstreams(os.Getenv("MCP_UPSTREAMS"))
	if err != nil {
		return nil, err
	}

	mcpStrictDigestPin := false
	if v := os.Getenv("MCP_STRICT_DIGEST_PIN"); v != "" {
		parsed, err := strconv.ParseBool(v)
		if err != nil {
			return nil, fmt.Errorf("invalid MCP_STRICT_DIGEST_PIN value %q: %w", v, err)
		}
		mcpStrictDigestPin = parsed
	}

	autoPromptCache := false
	if v := os.Getenv("AUTO_PROMPT_CACHE"); v != "" {
		parsed, err := strconv.ParseBool(v)
		if err != nil {
			return nil, fmt.Errorf("invalid AUTO_PROMPT_CACHE value %q: %w", v, err)
		}
		autoPromptCache = parsed
	}

	autoPromptCacheMinChars := defaultAutoPromptCacheMinChars
	if v := os.Getenv("AUTO_PROMPT_CACHE_MIN_CHARS"); v != "" {
		parsed, err := strconv.Atoi(v)
		if err != nil || parsed <= 0 {
			return nil, fmt.Errorf("invalid AUTO_PROMPT_CACHE_MIN_CHARS value %q", v)
		}
		autoPromptCacheMinChars = parsed
	}

	// A gateway with nowhere to get a provider key would start cleanly and
	// then refuse every request, which is the failure that looks like health.
	if gatewayCredential == "" && !(allowEnvKeys && len(providerKeys) > 0) {
		return nil, fmt.Errorf("no provider key source: give the gateway its registered credential, as "+
			"ZENTINELLE_GATEWAY_CREDENTIAL or in the file at ZENTINELLE_GATEWAY_CREDENTIAL_FILE (default %s)",
			defaultGatewayCredentialFile)
	}

	return &Config{
		Port:                  port,
		ZentinelleURL:         zentinelleURL,
		ProviderAPIKeys:       providerKeys,
		ProviderBaseURLs:      providerBaseURLs,
		FailoverProviders:     failoverProviders,
		MCPUpstreams:          mcpUpstreams,
		MCPStrictDigestPin:      mcpStrictDigestPin,
		AutoPromptCache:         autoPromptCache,
		AutoPromptCacheMinChars: autoPromptCacheMinChars,
		AllowEnvProviderKeys:    allowEnvKeys,
		GatewayCredential:     gatewayCredential,
		GatewayCredentialFile: gatewayCredentialFile,
		TenantID:              os.Getenv("ZENTINELLE_TENANT_ID"),
		ClusterID:             os.Getenv("ZENTINELLE_CLUSTER_ID"),
		HeartbeatInterval:     heartbeatInterval,
		Instance:              instance,
		ControlPlaneURL:       controlPlaneURL,
		FailOpen:              failOpen,
		PolicyTimeout:         time.Duration(policyTimeoutMs) * time.Millisecond,
		MaxResponseBytes:      maxBytes,
		ShutdownDelay:         shutdownDelay,
		DrainTimeout:          drainTimeout,
		MetricsEMFInterval:    emfInterval,
		MetricsEMFNamespace:   envOr("METRICS_EMF_NAMESPACE", "Zentinelle/Gateway"),
	}, nil
}

// envSecondsAlias reads a whole number of seconds from primary, falling back
// to alias when primary is unset, and to fallback when both are unset.
func envSecondsAlias(primary, alias string, fallback, least, most int) (time.Duration, error) {
	if os.Getenv(primary) != "" {
		return envSeconds(primary, fallback, least, most)
	}
	if alias != "" && os.Getenv(alias) != "" {
		return envSeconds(alias, fallback, least, most)
	}
	return time.Duration(fallback) * time.Second, nil
}

// envSeconds reads a whole number of seconds from name, fallback when unset.
func envSeconds(name string, fallback, least, most int) (time.Duration, error) {
	seconds := fallback
	if v := os.Getenv(name); v != "" {
		parsed, err := strconv.Atoi(v)
		if err != nil || parsed < least || parsed > most {
			return 0, fmt.Errorf("invalid %s value %q: %d to %d", name, v, least, most)
		}
		seconds = parsed
	}
	return time.Duration(seconds) * time.Second, nil
}

// loadProviderKeys reads every PROVIDER_KEY_<NAME> from the environment, plus
// the three original <PROVIDER>_API_KEY variables.
//
// The old names still work, and deliberately: they are in every deployment's
// task definition and compose file, and a rename that silently drops a
// provider's key produces a gateway that starts cleanly and refuses every
// request to that provider. Where both are set the explicit one wins, since
// somebody who wrote PROVIDER_KEY_OPENAI meant it.
func loadProviderKeys(environ []string) map[string]string {
	keys := map[string]string{}

	for _, legacy := range []struct{ env, provider string }{
		{"OPENAI_API_KEY", "openai"},
		{"ANTHROPIC_API_KEY", "anthropic"},
		{"GOOGLE_API_KEY", "google"},
		{"OPENROUTER_API_KEY", "openrouter"},
		{"AZURE_OPENAI_API_KEY", "azure_openai"},
		{"AWS_BEARER_TOKEN_BEDROCK", "bedrock"},
		{"MISTRAL_API_KEY", "mistral"},
		{"DEEPSEEK_API_KEY", "deepseek"},
		{"VERTEX_API_KEY", "vertex"},
	} {
		if v := os.Getenv(legacy.env); v != "" {
			keys[legacy.provider] = v
		}
	}

	if keys["bedrock"] == "" {
		if ak, sk := os.Getenv("AWS_ACCESS_KEY_ID"), os.Getenv("AWS_SECRET_ACCESS_KEY"); ak != "" && sk != "" {
			payload := map[string]string{
				"access_key_id":     ak,
				"secret_access_key": sk,
			}
			if token := os.Getenv("AWS_SESSION_TOKEN"); token != "" {
				payload["session_token"] = token
			}
			if region := firstNonEmpty(os.Getenv("AWS_REGION"), os.Getenv("AWS_DEFAULT_REGION")); region != "" {
				payload["region"] = region
			}
			if encoded, err := json.Marshal(payload); err == nil {
				keys["bedrock"] = string(encoded)
			}
		}
	}

	const prefix = "PROVIDER_KEY_"
	for _, entry := range environ {
		name, value, found := strings.Cut(entry, "=")
		if !found || !strings.HasPrefix(name, prefix) || value == "" {
			continue
		}
		// PROVIDER_KEY_AZURE_OPENAI -> azure_openai, matching how a provider
		// names itself in the table rather than inventing a second spelling.
		provider := strings.ToLower(strings.TrimPrefix(name, prefix))
		if provider != "" {
			keys[provider] = value
		}
	}

	return keys
}

// ProviderKeys returns the provider names that have API keys configured,
// sorted so that logs and health output do not reorder between restarts.
func (c *Config) ProviderKeys() []string {
	configured := make([]string, 0, len(c.ProviderAPIKeys))
	for provider, key := range c.ProviderAPIKeys {
		if key != "" {
			configured = append(configured, provider)
		}
	}
	sort.Strings(configured)
	return configured
}

// loadProviderBaseURLs reads configurable upstream base URLs for self-hosted
// and deployment-specific providers (vLLM, Ollama, OpenAI-compatible, Azure OpenAI).
func loadProviderBaseURLs() map[string]string {
	urls := map[string]string{}
	for _, spec := range []struct{ env, provider string }{
		{"VLLM_BASE_URL", "vllm"},
		{"OLLAMA_BASE_URL", "ollama"},
		{"OPENAI_COMPATIBLE_BASE_URL", "openai_compatible"},
		{"AZURE_OPENAI_ENDPOINT", "azure_openai"},
		{"MISTRAL_BASE_URL", "mistral"},
		{"DEEPSEEK_BASE_URL", "deepseek"},
		{"VERTEX_BASE_URL", "vertex"},
	} {
		if v := strings.TrimRight(strings.TrimSpace(os.Getenv(spec.env)), "/"); v != "" {
			urls[spec.provider] = v
		}
	}
	return urls
}

// BaseURLForProvider returns the configured base URL override for the given
// provider, or empty string when none is configured.
func (c *Config) BaseURLForProvider(provider string) string {
	if c == nil || c.ProviderBaseURLs == nil {
		return ""
	}
	return c.ProviderBaseURLs[provider]
}

// KeyForProvider returns the API key for the given provider, or empty string.
func (c *Config) KeyForProvider(provider string) string {
	return c.ProviderAPIKeys[provider]
}

// ApplyIdentityHeaders adds the tenant and cluster this gateway speaks for to
// a request bound for Zentinelle. Nothing is sent when they are unset, so a
// single-cluster deployment's requests are unchanged.
func (c *Config) ApplyIdentityHeaders(req *http.Request) {
	if c.TenantID != "" {
		req.Header.Set("X-Zentinelle-Tenant", c.TenantID)
	}
	if c.ClusterID != "" {
		req.Header.Set("X-Zentinelle-Cluster", c.ClusterID)
	}
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

// parseMCPUpstreams parses MCP_UPSTREAMS from either a JSON object
// (e.g. {"github":"https://mcp.github.example/mcp"}) or comma-separated
// name=url pairs (e.g. github=https://mcp.github.example/mcp,postgres=http://pg-mcp:8080/mcp).
func parseMCPUpstreams(raw string) (map[string]string, error) {
	upstreams := map[string]string{}
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return upstreams, nil
	}

	if strings.HasPrefix(trimmed, "{") {
		var parsed map[string]string
		if err := json.Unmarshal([]byte(trimmed), &parsed); err != nil {
			return nil, fmt.Errorf("invalid MCP_UPSTREAMS JSON: %w", err)
		}
		for name, rawURL := range parsed {
			if err := addMCPUpstream(upstreams, name, rawURL); err != nil {
				return nil, err
			}
		}
		return upstreams, nil
	}

	for _, entry := range strings.Split(trimmed, ",") {
		entry = strings.TrimSpace(entry)
		if entry == "" {
			continue
		}
		name, rawURL, ok := strings.Cut(entry, "=")
		if !ok {
			return nil, fmt.Errorf("invalid MCP_UPSTREAMS entry %q: expected name=url", entry)
		}
		if err := addMCPUpstream(upstreams, name, rawURL); err != nil {
			return nil, err
		}
	}
	return upstreams, nil
}

func addMCPUpstream(upstreams map[string]string, name, rawURL string) error {
	name = strings.TrimSpace(name)
	rawURL = strings.TrimRight(strings.TrimSpace(rawURL), "/")
	if name == "" || strings.ContainsAny(name, "/ \t\r\n") {
		return fmt.Errorf("invalid MCP upstream name %q", name)
	}
	parsed, err := url.Parse(rawURL)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Host == "" {
		return fmt.Errorf("invalid MCP upstream URL %q for server %q", rawURL, name)
	}
	upstreams[name] = rawURL
	return nil
}
