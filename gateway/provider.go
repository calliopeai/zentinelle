package main

import (
	"net/http"
	"net/url"
	"regexp"
	"strings"
)

// Provider describes an upstream LLM API provider.
type Provider struct {
	Name       string
	BaseURL    string
	AuthHeader string
	AuthPrefix string
	// OptionalAuth allows local/self-hosted providers (e.g., vLLM, Ollama,
	// openai_compatible) to run without an API key when none is configured.
	// When a key is configured, AuthHeader/AuthPrefix is still injected.
	OptionalAuth bool
}

var providers = map[string]Provider{
	"openai": {
		Name:       "openai",
		BaseURL:    "https://api.openai.com",
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
	"anthropic": {
		Name:       "anthropic",
		BaseURL:    "https://api.anthropic.com",
		AuthHeader: "x-api-key",
		AuthPrefix: "",
	},
	"google": {
		Name:       "google",
		BaseURL:    "https://generativelanguage.googleapis.com",
		AuthHeader: "x-goog-api-key",
		AuthPrefix: "",
	},
	"openrouter": {
		Name:       "openrouter",
		BaseURL:    "https://openrouter.ai/api",
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
	"bedrock": {
		Name:       "bedrock",
		BaseURL:    bedrockDefaultBaseURL,
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
	"azure_openai": {
		Name:       "azure_openai",
		BaseURL:    "",
		AuthHeader: "api-key",
		AuthPrefix: "",
	},
	"vllm": {
		Name:         "vllm",
		BaseURL:      "http://localhost:8000",
		AuthHeader:   "Authorization",
		AuthPrefix:   "Bearer ",
		OptionalAuth: true,
	},
	"ollama": {
		Name:         "ollama",
		BaseURL:      "http://localhost:11434",
		AuthHeader:   "Authorization",
		AuthPrefix:   "Bearer ",
		OptionalAuth: true,
	},
	"openai_compatible": {
		Name:         "openai_compatible",
		BaseURL:      "",
		AuthHeader:   "Authorization",
		AuthPrefix:   "Bearer ",
		OptionalAuth: true,
	},
	"mistral": {
		Name:       "mistral",
		BaseURL:    "https://api.mistral.ai",
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
	"deepseek": {
		Name:       "deepseek",
		BaseURL:    "https://api.deepseek.com",
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
	"vertex": {
		Name:       "vertex",
		BaseURL:    "https://us-central1-aiplatform.googleapis.com",
		AuthHeader: "Authorization",
		AuthPrefix: "Bearer ",
	},
}

// upstreamOverride, when set, sends every provider's traffic to one base URL
// instead. It is set only at link time, by the local scale-out load script
// (scripts/gateway_scale_load.py) pointing the gateway at its stub provider:
// go build -ldflags "-X main.upstreamOverride=http://127.0.0.1:PORT". No
// environment variable or request reaches it, and release builds leave it
// empty.
var upstreamOverride string

func init() {
	if upstreamOverride == "" {
		return
	}
	for name, p := range providers {
		p.BaseURL = upstreamOverride
		providers[name] = p
	}
}

// DetectProvider determines the provider from the request path.
// Returns the provider config and the remaining path to forward upstream.
//
// Path patterns:
//
//	/v1/chat/completions  → openai, /v1/chat/completions
//	/v1/completions       → openai, /v1/completions
//	/v1/models            → openai, /v1/models
//	/v1/messages          → anthropic, /v1/messages
//	/v1beta/models/...    → google, /v1beta/models/...
//	/proxy/{provider}/... → explicit, /{remaining}
func DetectProvider(path string) (Provider, string, bool) {
	// Explicit provider routing: /proxy/{provider}/...
	if strings.HasPrefix(path, "/proxy/") {
		rest := strings.TrimPrefix(path, "/proxy/")
		slashIdx := strings.Index(rest, "/")
		if slashIdx < 0 {
			// /proxy/openai with no trailing path
			provName := canonicalProviderName(rest)
			if p, ok := providers[provName]; ok {
				return p, "/", true
			}
			return Provider{}, "", false
		}
		provName := canonicalProviderName(rest[:slashIdx])
		remaining := rest[slashIdx:]
		if p, ok := providers[provName]; ok {
			// For OpenAI-compatible explicit routing, prefix /v1 if not already present
			if (provName == "openai" || provName == "openrouter" || provName == "vllm" || provName == "ollama" || provName == "openai_compatible" || provName == "mistral" || provName == "deepseek") && !strings.HasPrefix(remaining, "/v1") {
				remaining = "/v1" + remaining
			}
			return p, remaining, true
		}
		return Provider{}, "", false
	}

	// Direct provider prefix routing (#556): /mistral/..., /deepseek/..., /vertex/...
	switch {
	case strings.HasPrefix(path, "/mistral/"):
		remaining := strings.TrimPrefix(path, "/mistral")
		if !strings.HasPrefix(remaining, "/v1") {
			remaining = "/v1" + remaining
		}
		return providers["mistral"], remaining, true

	case strings.HasPrefix(path, "/deepseek/"):
		remaining := strings.TrimPrefix(path, "/deepseek")
		if !strings.HasPrefix(remaining, "/v1") {
			remaining = "/v1" + remaining
		}
		return providers["deepseek"], remaining, true

	case strings.HasPrefix(path, "/vertex/"):
		remaining := strings.TrimPrefix(path, "/vertex")
		return providers["vertex"], remaining, true
	}

	// Auto-detect from path
	switch {
	case strings.HasPrefix(path, "/openai/deployments/"):
		return providers["azure_openai"], path, true

	case strings.HasPrefix(path, "/v1/messages"):
		return providers["anthropic"], path, true

	case strings.HasPrefix(path, "/v1beta/"):
		return providers["google"], path, true

	case strings.HasPrefix(path, "/v1/"):
		return providers["openai"], path, true

	default:
		return Provider{}, "", false
	}
}

// inferenceRoutes are the upstream paths the gateway forwards, per provider.
// Everything else on a provider's API (files, batches, fine-tunes, vector
// stores, account endpoints) would run on the tenant's key with an empty
// policy context, since policy only reads a request body (T8). The Django
// proxy forwards the same list.
var inferenceRoutes = map[string]*regexp.Regexp{
	"openai":    regexp.MustCompile(`^/v1/(chat/completions|completions|responses|embeddings)$`),
	"anthropic": regexp.MustCompile(`^/v1/(messages|messages/count_tokens|complete)$`),
	"google": regexp.MustCompile(`^/v1(beta)?/models/[A-Za-z0-9._-]+:` +
		`(generateContent|streamGenerateContent|countTokens|embedContent|batchEmbedContents)$`),
	"openrouter":        regexp.MustCompile(`^/v1/(chat/completions|completions|embeddings)$`),
	"bedrock":           regexp.MustCompile(`^/model/[A-Za-z0-9._:%-]+/(converse|converse-stream)$`),
	"azure_openai":      regexp.MustCompile(`^/openai/deployments/[A-Za-z0-9._-]+/(chat/completions|completions|embeddings)$`),
	"vllm":              regexp.MustCompile(`^/v1/(chat/completions|completions|responses|embeddings)$`),
	"ollama":            regexp.MustCompile(`^/v1/(chat/completions|completions|responses|embeddings)$`),
	"openai_compatible": regexp.MustCompile(`^/v1/(chat/completions|completions|responses|embeddings)$`),
	"mistral":           regexp.MustCompile(`^/v1/(chat/completions|completions|embeddings|fim/completions)$`),
	"deepseek":          regexp.MustCompile(`^/v1/(chat/completions|completions|embeddings)$`),
	"vertex": regexp.MustCompile(`^/(v1(beta1?)?/)?(projects/[A-Za-z0-9._-]+/locations/[A-Za-z0-9._-]+/publishers/[A-Za-z0-9._-]+/)?models/[A-Za-z0-9._-]+:` +
		`(generateContent|streamGenerateContent|countTokens|embedContent|batchEmbedContents|predict)$`),
}

func canonicalProviderName(name string) string {
	switch name {
	case "aws_bedrock":
		return "bedrock"
	case "vertex_ai":
		return "vertex"
	default:
		return name
	}
}

// IsInferenceRoute reports whether a request may be forwarded: a POST to one
// of the provider's inference routes.
func IsInferenceRoute(provider Provider, method, upstreamPath string) bool {
	route, ok := inferenceRoutes[provider.Name]
	return ok && method == http.MethodPost && route.MatchString(upstreamPath)
}

// hopByHopHeaders are headers that must not be forwarded to upstream providers.
var hopByHopHeaders = map[string]bool{
	"connection":          true,
	"keep-alive":          true,
	"proxy-authenticate":  true,
	"proxy-authorization": true,
	"te":                  true,
	"trailers":            true,
	"transfer-encoding":   true,
	"upgrade":             true,
	"host":                true,
	"x-zentinelle-key":            true,
	"x-zentinelle-bedrock-region": true,
	"x-real-ip":                   true,
	"x-forwarded-for":     true,
	"x-forwarded-proto":   true,
	"x-forwarded-host":    true,
}

// clientCredentialHeaders carry a provider credential, and the client's are
// never forwarded (#380). The gateway sets the provider's auth header itself.
// All three are dropped whatever the provider: an Anthropic request carrying
// an Authorization bearer, or an OpenAI one carrying x-api-key, would
// otherwise reach the provider with the client's credential beside the
// injected one. Every AuthHeader in the providers table must be listed here,
// and a test holds the table to that.
var clientCredentialHeaders = map[string]bool{
	"authorization":        true,
	"x-api-key":            true,
	"api-key":              true,
	"x-goog-api-key":       true,
	"x-amz-security-token": true,
	"x-amz-date":           true,
	"x-amz-content-sha256": true,
}

// ShouldForwardHeader returns true if the header should be forwarded upstream.
func ShouldForwardHeader(name string) bool {
	lower := strings.ToLower(name)
	return !hopByHopHeaders[lower] && !clientCredentialHeaders[lower]
}

// withoutKeyParam drops the `key` query parameter, which is how Google takes
// an API key in the URL, so a client-supplied key cannot ride along in the
// query string either. None of the routed providers uses `key` for anything
// else. Every other parameter is kept exactly as sent, encoding and order
// included.
func withoutKeyParam(rawQuery string) string {
	if rawQuery == "" {
		return ""
	}
	kept := make([]string, 0, strings.Count(rawQuery, "&")+1)
	for _, part := range strings.Split(rawQuery, "&") {
		name, _, _ := strings.Cut(part, "=")
		if unescaped, err := url.QueryUnescape(name); err == nil {
			name = unescaped
		}
		if name == "key" {
			continue
		}
		kept = append(kept, part)
	}
	return strings.Join(kept, "&")
}
