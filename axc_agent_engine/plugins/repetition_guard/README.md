# repetition_guard

[中文](README.zh-CN.md)

## Purpose

Detect repeated calls, tool results and responses and enforce configured limits.

## Registration and configuration

```python
from axc_agent_engine.plugins.repetition_guard.plugin import RepetitionGuardPlugin

registry.register(RepetitionGuardPlugin)
```

```yaml
plugins:
  repetition_guard:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `rules` | `[{"type": "same_call", "limit": 3}, {"type": "same_tool", "limit": 20}, {"type": "total_tool", "limit": 100}]` | Rules |
| `enable_text_repetition` | `true` | Enable text repetition |
| `tool_allowlist` | `[]` | Tool allowlist |
| `tool_overrides` | `{}` | Tool overrides |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
