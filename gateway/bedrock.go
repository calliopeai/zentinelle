package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strings"
	"time"
)

const bedrockDefaultBaseURL = "https://bedrock-runtime.us-east-1.amazonaws.com"

var bedrockRegionPattern = regexp.MustCompile(`^[a-z]{2}(?:-[a-z]+)+-[0-9]$`)

// bedrockCredentials holds either AWS IAM credentials for SigV4 signing or a
// Bedrock API key bearer token.
type bedrockCredentials struct {
	AccessKeyID     string
	SecretAccessKey string
	SessionToken    string
	Region          string
	BearerToken     string
}

func (c bedrockCredentials) usesSigV4() bool {
	return c.AccessKeyID != "" && c.SecretAccessKey != ""
}

// parseBedrockCredentials decodes a stored or environment Bedrock credential.
// JSON objects select SigV4 IAM signing (access_key_id + secret_access_key,
// optional session_token and region) or an explicit bearer_token; plain strings
// are sent as Amazon Bedrock API key bearer tokens.
func parseBedrockCredentials(raw string) (bedrockCredentials, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return bedrockCredentials{}, errors.New("empty bedrock credential")
	}
	if strings.HasPrefix(trimmed, "{") {
		var payload struct {
			AccessKeyID          string `json:"access_key_id"`
			AccessKeyIDCamel     string `json:"accessKeyId"`
			SecretAccessKey      string `json:"secret_access_key"`
			SecretAccessKeyCamel string `json:"secretAccessKey"`
			SessionToken         string `json:"session_token"`
			SessionTokenCamel    string `json:"sessionToken"`
			Region               string `json:"region"`
			BearerToken          string `json:"bearer_token"`
			BearerTokenCamel     string `json:"bearerToken"`
		}
		if err := json.Unmarshal([]byte(trimmed), &payload); err != nil {
			return bedrockCredentials{}, fmt.Errorf("invalid bedrock credentials JSON: %w", err)
		}
		creds := bedrockCredentials{
			AccessKeyID:     firstNonEmpty(payload.AccessKeyID, payload.AccessKeyIDCamel),
			SecretAccessKey: firstNonEmpty(payload.SecretAccessKey, payload.SecretAccessKeyCamel),
			SessionToken:    firstNonEmpty(payload.SessionToken, payload.SessionTokenCamel),
			Region:          strings.TrimSpace(payload.Region),
			BearerToken:     firstNonEmpty(payload.BearerToken, payload.BearerTokenCamel),
		}
		if creds.usesSigV4() || creds.BearerToken != "" {
			return creds, nil
		}
		return bedrockCredentials{}, errors.New("bedrock credentials JSON requires access_key_id and secret_access_key, or bearer_token")
	}
	return bedrockCredentials{BearerToken: trimmed}, nil
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if trimmed := strings.TrimSpace(v); trimmed != "" {
			return trimmed
		}
	}
	return ""
}

// resolveBedrockRegion returns a validated AWS region for the Bedrock runtime
// endpoint. Validation prevents host injection into bedrock-runtime.<region>.amazonaws.com.
func resolveBedrockRegion(creds bedrockCredentials, headerRegion string) (string, error) {
	if r := strings.TrimSpace(headerRegion); r != "" {
		if !bedrockRegionPattern.MatchString(r) {
			return "", fmt.Errorf("invalid AWS Bedrock region %q", r)
		}
		return r, nil
	}
	if r := strings.TrimSpace(creds.Region); r != "" {
		if !bedrockRegionPattern.MatchString(r) {
			return "", fmt.Errorf("invalid AWS Bedrock region %q in stored credentials", r)
		}
		return r, nil
	}
	for _, envVar := range []string{"AWS_REGION", "AWS_DEFAULT_REGION"} {
		if r := strings.TrimSpace(os.Getenv(envVar)); r != "" {
			if bedrockRegionPattern.MatchString(r) {
				return r, nil
			}
		}
	}
	return "us-east-1", nil
}

// bedrockUpstreamBaseURL returns the Bedrock runtime base URL for region,
// preserving any test or link-time upstream override.
func bedrockUpstreamBaseURL(provider Provider, region string) string {
	if provider.BaseURL != "" && provider.BaseURL != bedrockDefaultBaseURL {
		return provider.BaseURL
	}
	return fmt.Sprintf("https://bedrock-runtime.%s.amazonaws.com", region)
}

// encodeBedrockModelPath percent-encodes the modelId segment (e.g. ":" -> "%3A")
// for the upstream Bedrock runtime request path.
func encodeBedrockModelPath(upstreamPath string) string {
	const prefix = "/model/"
	if !strings.HasPrefix(upstreamPath, prefix) {
		return upstreamPath
	}
	rest := upstreamPath[len(prefix):]
	slash := strings.Index(rest, "/")
	if slash < 0 {
		return upstreamPath
	}
	modelID := rest[:slash]
	if unescaped, err := url.PathUnescape(modelID); err == nil {
		modelID = unescaped
	}
	return prefix + awsURIEncode(modelID) + rest[slash:]
}

// applyBedrockAuth authenticates an upstream Bedrock request via SigV4 or
// Amazon Bedrock API key bearer auth.
func applyBedrockAuth(req *http.Request, body []byte, creds bedrockCredentials, region string, now time.Time) error {
	if creds.usesSigV4() {
		return signBedrockSigV4(req, body, creds, region, now)
	}
	req.Header.Set("Authorization", "Bearer "+creds.BearerToken)
	return nil
}

// signBedrockSigV4 signs req with AWS Signature Version 4 for service "bedrock".
func signBedrockSigV4(req *http.Request, body []byte, creds bedrockCredentials, region string, now time.Time) error {
	utc := now.UTC()
	amzDate := utc.Format("20060102T150405Z")
	dateStamp := utc.Format("20060102")

	payloadHash := sha256HexBytes(body)
	req.Header.Set("X-Amz-Date", amzDate)
	req.Header.Set("X-Amz-Content-Sha256", payloadHash)
	if creds.SessionToken != "" {
		req.Header.Set("X-Amz-Security-Token", creds.SessionToken)
	} else {
		req.Header.Del("X-Amz-Security-Token")
	}
	req.Header.Del("Authorization")

	host := req.Host
	if host == "" {
		host = req.URL.Host
	}

	canonicalHeaders, signedHeaders := sigV4CanonicalHeaders(req.Header, host)
	canonicalRequest := strings.Join([]string{
		req.Method,
		sigV4CanonicalURI(req.URL),
		sigV4CanonicalQuery(req.URL.RawQuery),
		canonicalHeaders,
		signedHeaders,
		payloadHash,
	}, "\n")

	credentialScope := fmt.Sprintf("%s/%s/bedrock/aws4_request", dateStamp, region)
	stringToSign := strings.Join([]string{
		"AWS4-HMAC-SHA256",
		amzDate,
		credentialScope,
		sha256HexBytes([]byte(canonicalRequest)),
	}, "\n")

	signingKey := sigV4DeriveKey(creds.SecretAccessKey, dateStamp, region, "bedrock")
	signature := hex.EncodeToString(hmacSHA256Bytes(signingKey, []byte(stringToSign)))

	req.Header.Set("Authorization", fmt.Sprintf(
		"AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s",
		creds.AccessKeyID, credentialScope, signedHeaders, signature,
	))
	return nil
}

func sigV4CanonicalURI(u *url.URL) string {
	rawPath := u.EscapedPath()
	if rawPath == "" {
		return "/"
	}
	// AWS SigV4 (non-S3 services) double-encodes URI segments so a percent-encoded
	// model id like v1%3A0 becomes v1%253A0 in the canonical URI.
	parts := strings.Split(rawPath, "/")
	for i, part := range parts {
		parts[i] = awsURIEncode(part)
	}
	return strings.Join(parts, "/")
}

func sigV4CanonicalQuery(rawQuery string) string {
	if rawQuery == "" {
		return ""
	}
	values, err := url.ParseQuery(rawQuery)
	if err != nil {
		return rawQuery
	}
	keys := make([]string, 0, len(values))
	for k := range values {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var pairs []string
	for _, k := range keys {
		ek := awsURIEncode(k)
		vals := append([]string(nil), values[k]...)
		sort.Strings(vals)
		for _, v := range vals {
			pairs = append(pairs, ek+"="+awsURIEncode(v))
		}
	}
	return strings.Join(pairs, "&")
}

func sigV4CanonicalHeaders(h http.Header, host string) (canonical string, signed string) {
	lowerMap := map[string][]string{
		"host": {strings.TrimSpace(host)},
	}
	for k, vals := range h {
		lk := strings.ToLower(k)
		if lk == "host" {
			continue
		}
		cleaned := make([]string, 0, len(vals))
		for _, v := range vals {
			cleaned = append(cleaned, collapseSpaces(strings.TrimSpace(v)))
		}
		lowerMap[lk] = append(lowerMap[lk], cleaned...)
	}
	names := make([]string, 0, len(lowerMap))
	for k := range lowerMap {
		names = append(names, k)
	}
	sort.Strings(names)

	var sb strings.Builder
	for _, name := range names {
		sb.WriteString(name)
		sb.WriteByte(':')
		sb.WriteString(strings.Join(lowerMap[name], ","))
		sb.WriteByte('\n')
	}
	return sb.String(), strings.Join(names, ";")
}

func collapseSpaces(s string) string {
	return strings.Join(strings.Fields(s), " ")
}

func awsURIEncode(s string) string {
	var sb strings.Builder
	for i := 0; i < len(s); i++ {
		c := s[i]
		if (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
			c == '-' || c == '_' || c == '.' || c == '~' {
			sb.WriteByte(c)
		} else {
			fmt.Fprintf(&sb, "%%%02X", c)
		}
	}
	return sb.String()
}

func sha256HexBytes(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func hmacSHA256Bytes(key, data []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write(data)
	return mac.Sum(nil)
}

func sigV4DeriveKey(secret, dateStamp, region, service string) []byte {
	kDate := hmacSHA256Bytes([]byte("AWS4"+secret), []byte(dateStamp))
	kRegion := hmacSHA256Bytes(kDate, []byte(region))
	kService := hmacSHA256Bytes(kRegion, []byte(service))
	return hmacSHA256Bytes(kService, []byte("aws4_request"))
}
