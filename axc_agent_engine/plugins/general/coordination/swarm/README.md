# swarm

[中文](README.zh-CN.md)

## Purpose

Submit batches of dependent contract tasks; host resources control concurrency.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, SwarmPlugin

registry = PluginRegistry()
registry.register_plugin(SwarmPlugin)
```

```yaml
plugins:
  swarm:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `allowed_agents` | `[]` | allowed_agents |
| `denied_agents` | `[]` | denied_agents |

## Tools and dependencies

Declared tools: `delegate_tasks`

Required runtime service: `TASKS` from `plugins.runtime.task_runtime.contracts`. Mount `task_runtime_plugin(TaskResources(...))` through `create_host(runtime_plugins=...)` before initializing this Agent behavior plugin. The host supplies stores, artifact storage and verifiers. Missing task services fail. The behavior manifest has no hard plugin dependencies; this does not mean the runtime service is optional.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host entry point

Register `SwarmPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.
