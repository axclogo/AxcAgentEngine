# output_format

[中文](README.zh-CN.md)

## Purpose

Validate structured output and apply explicitly configured repair attempts.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, OutputFormatPlugin

registry = PluginRegistry()
registry.register_plugin(OutputFormatPlugin)
```

```yaml
plugins:
  output_format:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `type` | `""` | Type |
| `schema` | `{}` | Schema |
| `template` | `""` | Template |
| `constraints` | `""` | Constraints |
| `strict` | `false` | Strict |
| `auto_repair` | `true` | Auto repair |
| `repair_attempts` | `1` | Repair attempts |
| `repair_timeout` | `30` | Repair timeout |
| `max_output_chars` | `0` | Max output chars |
| `schema_id` | `""` | Schema ID |
| `schema_version` | `""` | Schema version |

## Tools and dependencies

Declared tools: `output_format_validate`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before initializing the Agent behavior; the manifest does not choose a model or provider.

## Validation and failure boundaries

`jsonschema` is a required dependency. The plugin uses complete JSON Schema validation with no handwritten fallback. For `type: json_schema`, invalid schemas raise `SchemaError` during instance initialization, before primary or repair model calls; unknown `$schema` dialects are rejected. Output violations of a valid schema follow `strict`, `auto_repair`, and `repair_attempts`. `NaN`, `Infinity`, and `-Infinity` are JSON parse errors eligible for explicitly configured repair; this check targets those literals rather than imposing the floating-point range on JSON syntax.

The validator never downloads external `$ref` resources. Local `$defs` references work; unresolved references raise `SchemaError` and do not trigger output repair. Validation results and audit metadata no longer contain `degraded`.

Repair-provider errors, including its own `TimeoutError` and cancellation-cleanup errors, propagate unchanged instead of becoming output violations or additional repair attempts. Only this plugin’s `repair_timeout` deadline raises `ExecutionTimeoutError`; suppressing its cancellation and returning late cannot turn an expired repair into success. Normally returned but invalid content still follows the configured repair-attempt limit.

## Host API

Register `OutputFormatPlugin` from the main host; catch `OutputContractError` from `axc_agent_engine.plugins.general.output.output_format.host`. Strict final-output validation raises this `PluginError` subtype when validation/allowed repair cannot satisfy the contract; `errors` lists the violations and `envelope` carries the contract error. This does not undo tool side effects. The error can also be constructed from errors/details without I/O. Invalid configured JSON Schema raises `SchemaError` during initialization; repair provider failures propagate. Validation/repair helpers and prompts are implementation details, not standalone host services.

`constraints` is a string for text output: the final text must contain it literally. Markdown validates headings derived from `template`; JSON uses `schema`. Unknown format names fail configuration validation. `constraints` does not accept object-style rules.
