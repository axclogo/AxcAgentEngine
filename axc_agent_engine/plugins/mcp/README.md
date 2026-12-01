# mcp

[中文](README.zh-CN.md)

## Purpose

Connect configured MCP servers and expose their allowed tools with local policy metadata.

## Registration and configuration

```python
from axc_agent_engine.plugins.mcp.plugin import MCPPlugin

registry.register(MCPPlugin)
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

Declared tools: none; this plugin contributes hooks or execution policy.

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
