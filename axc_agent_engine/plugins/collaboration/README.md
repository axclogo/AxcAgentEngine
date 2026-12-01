# collaboration

[中文](README.zh-CN.md)

## Purpose

Delegate and inspect contract tasks, wait for results and publish task artifacts.

## Registration and configuration

```python
from axc_agent_engine.plugins.collaboration.plugin import CollaborationPlugin

registry.register(CollaborationPlugin)
```

```yaml
plugins:
  collaboration:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `allowed_agents` | `[]` | allowed_agents |
| `denied_agents` | `[]` | denied_agents |
| `expose_agent_list` | `true` | expose_agent_list |

## Tools and dependencies

Declared tools: `reconcile_task`, `agent_list`, `delegate_task`, `inspect_task`, `wait_task`, `cancel_task`, `publish_task_artifact`

Required runtime service: `TASKS` from `plugins.task_runtime.contracts`. Mount `task_runtime_plugin(TaskResources(...))` through `create_agent_host(runtime_plugins=...)` before initializing this Agent behavior plugin. The host supplies stores, artifact storage and verifiers. Missing task services fail. Agent-level `depends_on` is empty; this does not mean the runtime service is optional.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
