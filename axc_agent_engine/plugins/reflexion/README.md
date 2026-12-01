# reflexion

[中文](README.zh-CN.md)

## Purpose

Add model-assisted reflection after the configured number of rounds.

## Registration and configuration

```python
from axc_agent_engine.plugins.reflexion.plugin import ReflexionPlugin

registry.register(ReflexionPlugin)
```

```yaml
plugins:
  reflexion:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `start_after_round` | `3` | Start after round |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before registering this plugin; the manifest does not choose a model or provider.
