# compress

[中文](README.zh-CN.md)

## Purpose

Manage context budgets, recent history, summaries, recall and retained tool receipts.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, CompressPlugin

registry = PluginRegistry()
registry.register_plugin(CompressPlugin)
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

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before initializing the Agent behavior; the manifest does not choose a model or provider.

## External recall resource contract

An explicitly mounted recall resource implements both `search(query, top_k=...)` and `add_texts(texts, metadata)`. Methods may return a value or an awaitable. Search returns a list of mappings with string `text`, numeric `score`, and optional mapping `metadata`; external entries need matching `metadata.scope` before they can be recalled.

When configured, that external resource is the selected implementation: empty results and errors do not switch recall to local storage. Disabling recall avoids accessing it. Named boundaries belong to their Agent and session; anonymous runs keep run-local boundaries.

Manual `agent.compact_session(session_id)` raises `StateConflictError` when summary generation or boundary persistence is disabled, or there are no rounds to compact. A missing compression plugin raises `MissingServiceError`; a missing saved boundary raises `NotFoundError` through `get_compaction_state`, while `find_compaction_state` returns `None`.

Both `system` and `developer` messages retain their instruction roles through normalization, recent-round selection, summary assembly and context packing. Required instructions are not silently removed to fit the token budget.

## Host API

Register `CompressPlugin` from `axc_agent_engine.host`. Import `CompressionBoundary`, `CompressionBoundaryStore`, `InMemoryCompressionBoundaryStore`, `KVCompressionBoundaryStore`, `RecallMatch` and `RecallResource` from `axc_agent_engine.plugins.general.context.compress.host`. Mount a boundary store using `await template.instantiate(..., mounts={"boundaries": store})` and configure `boundary.resource: boundaries`; recall uses the analogous `recall.resource` key.

`CompressionBoundary.to_dict/from_dict` convert the record; malformed strict data raises Pydantic `ValidationError` (unknown/missing Python call arguments can raise `TypeError`). Store `load(agent, session)` returns a detached boundary or `None`; `save(boundary)` updates its timestamp and persists it; `delete` removes one record; `clear(agent)` removes that Agent's records. Memory delete/clear are idempotent. The KV adapter propagates underlying store errors, suppresses only missing individual delete, rejects an absent KV store, empty persistent session ID or mismatched stored ownership with `ValueError`. KV clear is sequential, not an atomic transaction.

`RecallResource.search(query, *, top_k)` returns `list[RecallMatch]` or an awaitable of that list. `add_texts(texts, metadata)` may be sync or async; its result is ignored. Entries contain text, score and optional metadata; only matching `metadata.scope` is selected. Named runs use `{agent: agent_name, session: session_id}`; anonymous runs add a run identity. Resource errors propagate without switching to local recall. Both resources remain host-owned after Agent close.

Context selection keeps each assistant tool-call batch together whenever any result is retained, including durable results from older rounds. Local recall ranks candidates before spending its token budget. Setting `file_restore.max_files: 0` also discards file snapshots restored from saved boundaries. Externalizing a large tool result preserves its structured content and explicit model view.

`compressed_threshold` retains its existing configuration name and sets the lower bound for low-relevance recall. Such entries are explicitly labeled as low-relevance recall; the label does not imply another model compression pass. The persisted compression boundary owns the summary without a second summary-state copy.
