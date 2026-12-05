# repetition_guard

[中文](README.zh-CN.md)

## Purpose

Detect repeated calls, tool results and responses and enforce configured limits.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, RepetitionGuardPlugin

registry = PluginRegistry()
registry.register_plugin(RepetitionGuardPlugin)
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

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host entry point

Register `RepetitionGuardPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

Each rule requires a supported `type`; explicit `limit` values and tool overrides must be non-negative integers. `same_call` and `same_tool` count consecutive calls, while `total_tool` counts that tool throughout the current run; a zero limit rejects its tool call immediately. Text patterns count consecutive matches and reset on a non-match.
