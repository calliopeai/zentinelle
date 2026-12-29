package main

import (
	"bytes"
	"encoding/json"
	"strings"
)

const defaultAutoPromptCacheMinChars = 4096

// rewriteRequestModel replaces the top-level JSON "model" string field with
// targetModel when it differs from targetModel, preserving all other fields.
// Returns the original body and rewritten=false on non-JSON input, empty
// targetModel, missing/non-string "model", or when the model already matches.
func rewriteRequestModel(body []byte, targetModel string) (newBody []byte, originalModel string, rewritten bool) {
	targetModel = strings.TrimSpace(targetModel)
	if len(body) == 0 || targetModel == "" {
		return body, "", false
	}

	payload, ok := decodeJSONObject(body)
	if !ok {
		return body, "", false
	}

	orig, ok := payload["model"].(string)
	if !ok || orig == "" {
		return body, "", false
	}
	if orig == targetModel {
		return body, orig, false
	}

	payload["model"] = targetModel
	marshaled, err := json.Marshal(payload)
	if err != nil {
		return body, "", false
	}
	return marshaled, orig, true
}

// injectAnthropicPromptCache injects Anthropic ephemeral prompt-cache
// breakpoints ("cache_control": {"type": "ephemeral"}) into large "system"
// prompts and "tools" arrays on /v1/messages JSON bodies (#595).
//
// Returns (newBody, true) only when at least one cache_control block was
// injected; otherwise returns (body, false).
func injectAnthropicPromptCache(body []byte, minChars int) (newBody []byte, injected bool) {
	if len(body) == 0 {
		return body, false
	}
	if minChars <= 0 {
		minChars = defaultAutoPromptCacheMinChars
	}

	payload, ok := decodeJSONObject(body)
	if !ok {
		return body, false
	}

	modified := false

	// 1. System prompt
	if sysRaw, exists := payload["system"]; exists && sysRaw != nil {
		switch sys := sysRaw.(type) {
		case string:
			if len(sys) >= minChars {
				payload["system"] = []interface{}{
					map[string]interface{}{
						"type": "text",
						"text": sys,
						"cache_control": map[string]interface{}{
							"type": "ephemeral",
						},
					},
				}
				modified = true
			}
		case []interface{}:
			alreadyCached := false
			totalTextLen := 0
			var lastTextBlock map[string]interface{}

			for _, item := range sys {
				block, ok := item.(map[string]interface{})
				if !ok {
					continue
				}
				if cc, hasCC := block["cache_control"]; hasCC && cc != nil {
					alreadyCached = true
				}
				if text, hasText := block["text"].(string); hasText {
					blockType, _ := block["type"].(string)
					if blockType == "" || blockType == "text" {
						totalTextLen += len(text)
						lastTextBlock = block
					}
				}
			}

			if !alreadyCached && lastTextBlock != nil && totalTextLen >= minChars {
				lastTextBlock["cache_control"] = map[string]interface{}{
					"type": "ephemeral",
				}
				modified = true
			}
		}
	}

	// 2. Tools array
	if toolsRaw, exists := payload["tools"]; exists && toolsRaw != nil {
		if tools, ok := toolsRaw.([]interface{}); ok && len(tools) > 0 {
			if lastTool, ok := tools[len(tools)-1].(map[string]interface{}); ok {
				if cc, hasCC := lastTool["cache_control"]; !hasCC || cc == nil {
					if serialized, err := json.Marshal(tools); err == nil && len(serialized) >= minChars {
						lastTool["cache_control"] = map[string]interface{}{
							"type": "ephemeral",
						}
						modified = true
					}
				}
			}
		}
	}

	if !modified {
		return body, false
	}

	marshaled, err := json.Marshal(payload)
	if err != nil {
		return body, false
	}
	return marshaled, true
}

// decodeJSONObject parses body into a JSON object map while preserving numeric
// precision via UseNumber.
func decodeJSONObject(body []byte) (map[string]interface{}, bool) {
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	var payload map[string]interface{}
	if err := dec.Decode(&payload); err != nil || payload == nil {
		return nil, false
	}
	return payload, true
}
