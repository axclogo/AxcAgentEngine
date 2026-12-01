# compress

[中文](README.zh-CN.md)

## Purpose

Manage context budgets, recent history, summaries, recall and retained tool receipts.

## Registration and configuration

```python
from axc_agent_engine.plugins.compress.plugin import CompressPlugin

registry.register(CompressPlugin)
```

```yaml
plugins:
  compress:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `tool_result` | `{}` | Tool result |
| `recent_window` | `{}` | Recent window |
| `context_window` | `{}` | Context window |
| `summary` | `{}` | Summary |
| `file_restore` | `{}` | File restore |
| `tool_summary` | `{}` | Tool summary |
| `durable_tools` | `{}` | Durable tools |
| `recall` | `{}` | Recall |
| `boundary` | `{}` | Boundary |

## Tools and dependencies

Declared tools: none; this plugin contributes hooks or execution policy.

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before registering this plugin; the manifest does not choose a model or provider.

## External recall resource contract

An explicitly mounted recall resource implements both `search(query, top_k=...)` and `add_texts(texts, metadata)`. Methods may return a value or an awaitable. Search returns a list of mappings with string `text`, numeric `score`, and optional mapping `metadata`; external entries need matching `metadata.scope` before they can be recalled.

When configured, that external resource is the selected implementation: empty results and errors do not switch recall to local storage. Disabling recall avoids accessing it. Named boundaries belong to their Agent and session; anonymous runs keep run-local boundaries.
