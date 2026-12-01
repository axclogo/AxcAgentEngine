# tracing

[中文](README.zh-CN.md)

## Purpose

Capture, sample, redact and export execution spans through configured sinks.

## Registration and configuration

```python
from axc_agent_engine.plugins.tracing.plugin import TracingPlugin

registry.register(TracingPlugin)
```

```yaml
plugins:
  tracing:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `output` | `"log"` | Output |
| `include_arguments` | `false` | Include arguments |
| `include_result` | `false` | Include result |
| `sample_rate` | `1.0` | Sample rate |
| `sample_errors` | `true` | Sample errors |
| `slow_span_ms` | `0` | Slow span ms |
| `recent_limit` | `200` | Recent limit |
| `queue_limit` | `1000` | Queue limit |
| `redact_keys` | `[]` | Redact keys |
| `audit_mode` | `false` | Audit mode |

## Tools and dependencies

Declared tools: `trace_status`, `get_trace`, `list_traces`

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
