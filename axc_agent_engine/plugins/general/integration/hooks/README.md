# hooks

[中文](README.zh-CN.md)

## Purpose

Apply configured rules at model, tool, error and planning hook boundaries.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, HooksPlugin

registry = PluginRegistry()
registry.register_plugin(HooksPlugin)
```

```yaml
plugins:
  hooks:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `rules` | `[]` | Rules |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host entry point

Register `HooksPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

Conditions apply to every configured event. Error and planning conditions receive the notification payload (`event` plus error text or plan/step fields). An empty `filter_tools.allowed` list removes all tools; omitting a filter rule leaves tools unchanged.

Notification callbacks may be synchronous or asynchronous. Asynchronous callbacks are awaited, and callback failures propagate to the invoking hook.
