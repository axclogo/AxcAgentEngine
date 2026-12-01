# safety

[中文](README.zh-CN.md)

## Purpose

Sanitize input and optionally detect prompt injection or mask sensitive output.

## Registration and configuration

```python
from axc_agent_engine.plugins.safety.plugin import SafetyPlugin

registry.register(SafetyPlugin)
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

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
