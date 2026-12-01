# cost_statistics

[中文](README.zh-CN.md)

## Purpose

Collect model token usage and tool-call counts for each run.

## Registration and configuration

```python
from axc_agent_engine.plugins.cost_statistics.plugin import CostStatisticsPlugin

registry.register(CostStatisticsPlugin)
```

```yaml
plugins:
  cost_statistics:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

No plugin-specific options.

## Tools and dependencies

Declared tools: `cost_statistics`

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
