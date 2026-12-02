# react

[中文](README.zh-CN.md)

## Purpose

Drive repeated model/tool rounds until completion or an explicit stop.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, ReActPlugin

registry = PluginRegistry()
registry.register_plugin(ReActPlugin)
```

```yaml
plugins:
  react:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

No plugin-specific options.

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

The behavior entrypoint in [manifest.json](manifest.json) requires `MODEL_TURN`. The runtime provider in [service.py](service.py)
publishes `MODEL_TURN`, `REACT_LOOP_FACTORY`, and `REACT_STEP_FACTORY`, and requires `TOOL_EXECUTOR`.
The official bundle selects this provider explicitly. POR and task orchestration request these public
service keys instead of importing ReAct implementation classes.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The `runtime` entrypoint provides shared execution services; `behavior` configures an Agent behavior. Both belong to this package and use the same manifest schema without merging their dependency declarations.

Closing a consumer stream cancels and joins its model and tool producers. Cleanup failures propagate instead of being swallowed or emitted as events into an already closed stream.

## Host entry point

Register `ReActPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

## Mode selection and focus

Select `runtime.strategy: react`; the official default host registers this strategy. Focus on adaptive next actions for interactive exploration and short tool tasks, without mandatory POR planning or EO candidate evaluation. See [five modes](../../../../../docs/SDK.md#五种循环模式).
