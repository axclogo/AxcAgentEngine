# por

[中文](README.zh-CN.md)

## Purpose

Plan work, execute steps, observe results and replan; task mode delegates through the task service.

## Registration and configuration

```python
from axc_agent_engine.plugins.por.plugin import PORPlugin

registry.register(PORPlugin)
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

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before registering this plugin; the manifest does not choose a model or provider.

## Cancellation and restoration

With a host checkpoint store, each confirmed tool round is saved before the next model call. A resumed shared step continues from the saved tool receipt without inserting its initial step prompt again. Parallel steps save their isolated message histories and usage in the same strategy checkpoint; restoring one remaining parallel step preserves that isolation. Completed steps are not re-executed.

Input supplied when resuming is admitted after the saved active steps finish, at the existing planning boundary. Unmerged step continuations are not forkable. If an external write started but never returned a definite result, automatic resume remains blocked until the host reconciles the outcome; cancellation cannot roll back external side effects.
