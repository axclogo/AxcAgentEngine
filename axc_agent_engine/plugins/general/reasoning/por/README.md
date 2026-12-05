# por

[中文](README.zh-CN.md)

## Purpose

Plan work, execute steps, observe results and replan; task mode delegates through the task service.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, PORPlugin

registry = PluginRegistry()
registry.register_plugin(PORPlugin)
```

```yaml
plugins:
  por:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `mode` | `"por_first"` | Routing mode |
| `max_parallel_steps` | `4` | Maximum parallel steps |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

Runtime interfaces required by the behavior manifest: `REACT_LOOP_FACTORY`, `REACT_STEP_FACTORY`, `MESSAGE_STORE_FACTORY`, `MODEL_RUN`, `AUXILIARY_MODEL`. The kernel validates availability and retains dependencies until this plugin closes.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before initializing the Agent behavior; the manifest does not choose a model or provider.

## Cancellation and restoration

With a host checkpoint store, each confirmed tool round is saved before the next model call. A resumed shared step continues from the saved tool receipt without inserting its initial step prompt again. Parallel steps save their isolated message histories and usage in the same strategy checkpoint; restoring one remaining parallel step preserves that isolation. Completed steps are not re-executed.

Input supplied when resuming is admitted after the saved active steps finish, at the existing planning boundary. Unmerged step continuations are not forkable. If an external write started but never returned a definite result, automatic resume remains blocked until the host reconciles the outcome; cancellation cannot roll back external side effects.

Closing a consumer stream, cancelling a run, or unloading an Agent waits for its active steps to finish cleanup. Cleanup failures propagate with the original exception; multiple parallel failures are retained in an exception group. A normal cancellation stays a cancellation. Ordinary graph execution failures still produce an `ERROR` event while the consumer is active.

## Host entry point

Register `PORPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

## Mode selection and focus

Select `runtime.strategy: por`; the official default host registers this strategy. Focus on decomposition, dependencies and replanning for complex projects and staged delivery, rather than ReAct local actions or EO candidate evaluation. See [five modes](../../../../../docs/SDK.md#五种循环模式).

Planning uses the declared ReAct step service and the active run's checkpoint callback. Final synthesis must return non-empty text; an empty model response raises an error instead of manufacturing a completion from step summaries.
