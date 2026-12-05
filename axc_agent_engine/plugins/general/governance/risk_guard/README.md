# risk_guard

[中文](README.zh-CN.md)

## Purpose

Apply configured risk rules before tool execution.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, RiskGuardPlugin

registry = PluginRegistry()
registry.register_plugin(RiskGuardPlugin)
```

```yaml
plugins:
  risk_guard:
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

The separate `runtime` entrypoint publishes `RISK_CLASSIFIER` and `SHELL_RISK_CLASSIFIER`. Registering the `RiskGuardPlugin` behavior class alone does not mount those services; the official host bundle selects the runtime provider explicitly.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The `runtime` entrypoint provides shared execution services; `behavior` configures an Agent behavior. Both belong to this package and use the same manifest schema without merging their dependency declarations.

## Host entry point

Register `RiskGuardPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

Configured rules escalate the current invocation from its declared risk level. The resulting level is used by human approval, capability policy and audit/tracing. It does not mutate the registered tool definition or a different concurrent invocation. Blocked calls are rejected immediately. An invalid static risk level raises instead of being treated as safe.
