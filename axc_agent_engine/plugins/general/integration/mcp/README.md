# mcp

[中文](README.zh-CN.md)

## Purpose

Connect configured MCP servers and expose their allowed tools with local policy metadata.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, MCPPlugin

registry = PluginRegistry()
registry.register_plugin(MCPPlugin)
```

```yaml
plugins:
  mcp:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `servers` | `[]` | Servers |
| `allowed_tools` | `[]` | Allowed tools |
| `denied_tools` | `[]` | Denied tools |
| `tool_overrides` | `{}` | Tool overrides |
| `capability` | `""` | Capability |
| `risk_level` | `"moderate"` | Risk level |
| `read_only` | `false` | Read only |
| `max_result_bytes` | `512000` | Max result bytes |

## Tools and dependencies

There are no static tool declarations. At execution startup, configured MCP servers are connected and discovered tools are registered as `mcp.<server>.<tool>`, subject to the configured allow/deny lists.

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

A request that exceeds its configured deadline fails even when the session callback suppresses cancellation
and returns late. Transport failures retain their original cause in `MCPTransportError`; provider timeouts are
not relabeled as local deadlines. If closing also fails, both errors are reported together and ownership is
retained for an explicit close retry. Calls are retried only when explicitly marked retryable.

The plugin owns the MCP sessions it opens from configured `servers` and closes them when the Agent unloads. Installing MCP dependencies or registering this plugin does not connect any server until execution startup. Configure credentials and server endpoints explicitly; failed startup or discovery stops execution rather than exposing a partial tool catalog.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host-managed connections

Use `axc_agent_engine.plugins.general.integration.mcp.host` for `MCPConnection`, `MCPConnectionConfig`, `MCPTool`, `MCPTransportError` and `MCPApplicationError`. `MCPPlugin` remains a main-host registration type. Install `axc-agent-engine[mcp]` before connecting; importing this host module does not open a session.

```python
from axc_agent_engine.plugins.general.integration.mcp.host import MCPConnection, MCPConnectionConfig

config = MCPConnectionConfig(name="catalog", transport="http", url="http://127.0.0.1:8000/mcp")
connection = MCPConnection(config)
try:
	await connection.connect()
	tools = await connection.list_tools()
	result = await connection.call_tool("lookup", {"key": "example"})
finally:
	await connection.close()
```

`MCPConnectionConfig` is a typed dictionary, not a credential loader. `stdio` needs `command` and optional `args`, `cwd`, `env`; `http` / `streamable_http` / `sse` need `url` and optional `headers`. `name` defaults to `unnamed`, transport defaults to stdio when a command exists and HTTP otherwise. `timeout` defaults to 60 seconds, `connect_timeout` to 30; `list_timeout` and `call_timeout` override the request timeout. Connection startup failures propagate; request transport failures raise `MCPTransportError`, server errors raise `MCPApplicationError`.

`list_tools()` returns `list[MCPTool]`; `call_tool(name, arguments, *, retryable=False)` returns normalized remote content. Listing may reconnect once; tool calls only retry when explicitly requested. `close()` releases the current connection; a later operation can reconnect. A connection created here belongs to the host, which must close it. It is separate from connections owned by an enabled MCP behavior plugin. Internal normalization and lifecycle helpers are not public host APIs.

Normalization joins plain text-only content. Mixed content keeps every block, including images and resources; structuredContent is retained with its accompanying content. The configuration transport choices match the implemented stdio, http, streamable_http and sse transports.

Remote application rejections become explicit failed tool results. Transport failures after the configured retry policy and local artifact persistence failures propagate and stop the run.
