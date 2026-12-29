# MCP Governance & Native JSON-RPC Proxy

Zentinelle governs Model Context Protocol (MCP) tool servers at two layers: a native **Go MCP JSON-RPC 2.0 Proxy** in the runtime gateway for zero-code network enforcement, and **`zentinelle-mcp` Python SDK middleware** for in-process MCP servers.

## Native Go MCP Proxy (`/mcp/<server>`)

The Go gateway exposes an authenticated JSON-RPC 2.0 reverse proxy at:

```http
POST /mcp/<server-name>
POST /mcp/<server-name>/<subpath>
```

### Configuration (`MCP_UPSTREAMS` & `MCP_STRICT_DIGEST_PIN`)

Register upstream MCP servers with `MCP_UPSTREAMS` using either a JSON object or comma-separated `name=url` pairs:

```bash
# JSON format
export MCP_UPSTREAMS='{"github":"https://mcp.github.internal/mcp","postgres":"http://pg-mcp.svc:8080/mcp"}'

# Equivalent CSV format
export MCP_UPSTREAMS='github=https://mcp.github.internal/mcp,postgres=http://pg-mcp.svc:8080/mcp'

# Reject tools/list responses if a server's tool schema digest changes after pinning
export MCP_STRICT_DIGEST_PIN=true
```

### Fail-Closed Security Properties

- **Authentication**: Every `/mcp/<server>` request requires `X-Zentinelle-Key: sk_agent_...`. Missing keys return HTTP `401`; unknown server names return HTTP `404`.
- **Plaintext inspection**: Compressed request bodies (`Content-Encoding` other than `identity`) are rejected with HTTP `415` so policy evaluation always inspects plaintext JSON-RPC payloads.
- **SSE & standard responses**: Supports both standard JSON-RPC responses and Server-Sent Events (`text/event-stream`).

## Policy Evaluation Mapping

Before forwarding any request upstream, the gateway parses the JSON-RPC 2.0 payload and evaluates it against the Zentinelle control plane (`gateway/mcp.go`):

| MCP JSON-RPC Method | Zentinelle Action | Policy Context Fields |
|---|---|---|
| `tools/call` | `mcp.tool_call` | `mcp_server`, `method`, `tool`, `tool_name`, `tool_args`, `request_id` |
| `resources/read` | `mcp.resource_read` | `mcp_server`, `method`, `resource_uri`, `request_id` |
| `prompts/get` | `mcp.prompt_get` | `mcp_server`, `method`, `tool`, `tool_name`, `tool_args`, `request_id` |
| Other methods (e.g. `tools/list`, `initialize`) | `mcp.request` | `mcp_server`, `method`, `request_id` |

When a policy denies a call, the gateway blocks it before reaching the MCP server and returns HTTP `403` with a JSON-RPC 2.0 error envelope using code **`-32003`** (preserving the caller's `id`):

```json
{
  "jsonrpc": "2.0",
  "id": "call-42",
  "error": {
    "code": -32003,
    "message": "Blocked by Zentinelle policy: Tool 'drop_table' is denied by policy"
  }
}
```

## Tool Manifest Digest Pinning (`tools/list`)

To detect MCP tool "rug-pulls" and silent schema mutations, the gateway inspects every `tools/list` response and computes a deterministic **SHA-256 hex digest** of the canonicalized, key-sorted, entry-sorted `result.tools` JSON array:

1. **First sight**: The digest is pinned in memory per `server-name` and returned in the response header:
   ```http
   X-Zentinelle-MCP-Digest: <sha256-hex>
   ```
2. **Subsequent calls matching the pin**: Forwarded normally with `X-Zentinelle-MCP-Digest`.
3. **Schema mutation detected**:
   - The gateway logs a warning and sets `X-Zentinelle-MCP-Digest-Changed: true`.
   - When `MCP_STRICT_DIGEST_PIN=false` (default, warn mode), the response is still delivered.
   - When `MCP_STRICT_DIGEST_PIN=true` (strict mode), the gateway withholds the response and returns HTTP `403` with JSON-RPC error code **`-32004`**:
     ```json
     {
       "jsonrpc": "2.0",
       "id": 2,
       "error": {
         "code": -32004,
         "message": "Blocked by Zentinelle MCP manifest pin: tool schema digest changed for \"github\""
       }
     }
     ```

## Output DLP on `tools/call` Responses

When the request-time policy evaluation sets `OutputFilterRequired` (for example, when a `content_filter` / DLP policy applies to the agent or tenant), the gateway:

1. Buffers and decodes the upstream `tools/call` response body.
2. Evaluates the decoded payload through `CheckOutputPolicy` (`provider = "mcp:<server>"`, `model = <tool_name>`).
3. Withholds the tool response with HTTP `403` and JSON-RPC error code `-32003` if sensitive secrets, PII, or prohibited content are detected; otherwise delivers the response to the agent.

## `zentinelle-mcp` Python SDK Middleware

For Python MCP servers (such as FastMCP or `mcp.server`) running in environments where you want in-process policy enforcement alongside or instead of the Go gateway proxy, install the Python SDK plugin from [calliopeai/zentinelle-sdk](https://github.com/calliopeai/zentinelle-sdk):

```bash
pip install zentinelle zentinelle-mcp
```

Wrap your MCP server tool handlers so each `tools/call`, `resources/read`, and `prompts/get` invocation evaluates against Zentinelle's `/api/zentinelle/v1/evaluate` endpoint with the same `mcp.tool_call` / `mcp.resource_read` / `mcp.prompt_get` action schema:

```python
from zentinelle import ZentinelleClient
from zentinelle_mcp import ZentinelleMCPMiddleware

client = ZentinelleClient(
    endpoint="https://zen.example.com",
    api_key="sk_agent_...",
)

middleware = ZentinelleMCPMiddleware(
    client=client,
    server_name="internal-tools",
    fail_closed=True,
)
```

Using both the Go gateway proxy at the network boundary and `zentinelle-mcp` inside custom servers provides defense-in-depth with unified audit logs and Prometheus metrics (`provider="mcp:<server>"`).

## Related Guides

- [Observability, OTLP & SIEM](observability-otlp.md) — Runaway tool-call loop detection and SIEM export
- [Dependable Controls](../dependable-controls.md) — Fail-closed policy enforcement and content scanning guarantees
- [Agent Host Protocol](../agent-host.md) — Tool hooks, approvals, and session correlation
