# human_in_the_loop

[中文](README.zh-CN.md)

## Purpose

Request human input and approval for tool calls and reconciliation proposals.

## Registration and configuration

```python
from axc_agent_engine.plugins.human_in_the_loop.plugin import HumanInTheLoopPlugin

registry.register(HumanInTheLoopPlugin)
```

```yaml
plugins:
  human_in_the_loop:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `risk_threshold` | `"dangerous"` | Risk threshold |
| `timeout` | `300` | Timeout |
| `auto_approve` | `[]` | Auto approve |
| `ask_human` | `true` | Ask human |

## Tools and dependencies

Declared tools: `ask_human`

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
