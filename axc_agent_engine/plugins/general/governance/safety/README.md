# safety

[中文](README.zh-CN.md)

## Purpose

Sanitize input and optionally detect prompt injection or mask sensitive output.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, SafetyPlugin

registry = PluginRegistry()
registry.register_plugin(SafetyPlugin)
```

```yaml
plugins:
  safety:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `prompt_injection` | `true` | Prompt injection |
| `pii_masking` | `false` | PII masking |
| `input_sanitize` | `true` | Input sanitize |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host entry point

Register `SafetyPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

With `pii_masking: true`, masking runs before observation hooks and covers string values recursively in tool content, summary, `llm_view` and `durable_summary`. It returns a detached output and leaves the provider object unchanged. Protected context receipts cannot be rewritten: if their content or records contain matching PII, the plugin raises `ProviderContractError` and requires redaction at the source. Dictionary keys, binary files and pre-existing artifact bytes are outside this text policy; producers own their redaction. Pattern detection is heuristic, not a complete prompt-injection or data-loss prevention boundary.
