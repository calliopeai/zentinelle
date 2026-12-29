package main

import (
	"encoding/json"
	"net/http"
	"strings"
)

// isFailoverStatus reports whether an upstream HTTP status code indicates a
// transient provider failure or rate limit that should trigger automatic
// multi-provider failover (#595).
func isFailoverStatus(code int) bool {
	switch code {
	case http.StatusTooManyRequests, // 429
		http.StatusBadGateway,         // 502
		http.StatusServiceUnavailable, // 503
		http.StatusGatewayTimeout,     // 504
		529:                           // Overloaded (Anthropic / Cloudflare)
		return true
	default:
		return false
	}
}

// parseFailoverProviders parses FAILOVER_PROVIDERS from either a JSON object
// (e.g. {"openai":["openrouter","anthropic"]}) or comma-separated src=dst1|dst2
// entries (e.g. openai=openrouter|anthropic,anthropic=bedrock).
//
// Provider names are normalized to lowercase canonical names. Empty, invalid,
// duplicate, or self-referential entries are ignored so a malformed env value
// never crashes gateway startup.
func parseFailoverProviders(raw string) map[string][]string {
	result := map[string][]string{}
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return result
	}

	if strings.HasPrefix(trimmed, "{") {
		var parsed map[string][]string
		if err := json.Unmarshal([]byte(trimmed), &parsed); err != nil {
			return result
		}
		for src, dsts := range parsed {
			addFailoverMapping(result, src, dsts)
		}
		return result
	}

	for _, entry := range strings.Split(trimmed, ",") {
		entry = strings.TrimSpace(entry)
		if entry == "" {
			continue
		}
		src, dstList, ok := strings.Cut(entry, "=")
		if !ok {
			continue
		}
		addFailoverMapping(result, src, strings.Split(dstList, "|"))
	}
	return result
}

func addFailoverMapping(out map[string][]string, rawSrc string, rawDsts []string) {
	src := canonicalProviderName(strings.ToLower(strings.TrimSpace(rawSrc)))
	if src == "" {
		return
	}

	seen := map[string]bool{src: true}
	var clean []string
	for _, rawDst := range rawDsts {
		dst := canonicalProviderName(strings.ToLower(strings.TrimSpace(rawDst)))
		if dst == "" || seen[dst] {
			continue
		}
		seen[dst] = true
		clean = append(clean, dst)
	}
	if len(clean) > 0 {
		out[src] = clean
	}
}
