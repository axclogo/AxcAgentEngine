# tracing

[中文](README.zh-CN.md)

## Purpose

Capture, sample, redact and export execution spans through configured sinks.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, TracingPlugin

registry = PluginRegistry()
registry.register_plugin(TracingPlugin)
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

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host API

Register `TracingPlugin` from the main host; `TraceExporter` is imported from `axc_agent_engine.plugins.general.observability.tracing.host`. Inject it using `await template.instantiate(..., mounts={"tracing.exporter": exporter})`. The callback receives one span dictionary and returns `None` or a coroutine resolving to `None`. Sync exceptions propagate immediately; async work is tracked and drained during close, which reports its failures. A full bounded export queue or scheduling without an event loop raises `RuntimeError`. Export may already have written externally before a later failure; close does not roll back spans or close the injected exporter/store. Existing `HostServices.span_store` remains the main-host persistence interface.

Normal shutdown waits for all started exports before reporting failures. If close is interrupted with already-observed export failures, those originals are reported with the close interruption retained as context; this failed attempt does not establish that outstanding exports have finished. One ordinary failure is preserved as the original exception; multiple failures or an independently cancelled export are reported as a `BaseExceptionGroup` retaining the originals. A cancelled close waiter or plugin-close deadline leaves unfinished exports tracked for a later close attempt; it does not cancel their external writes. Already reported failures are consumed once, so a successful retry does not replay them. The injected exporter remains host-owned.

Terminal tool spans use the effective invocation risk after behavior hooks. On execution failure or cancellation, unfinished model/tool spans are closed as failed before the root span; they do not remain dangling. When combined with `safety.pii_masking`, result observation occurs after that text policy.
