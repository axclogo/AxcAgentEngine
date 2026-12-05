# memory

[中文](README.zh-CN.md)

## Purpose

Extract, retain and recall scoped facts with privacy and decay policies.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, MemoryPlugin

registry = PluginRegistry()
registry.register_plugin(MemoryPlugin)
```

```yaml
plugins:
  memory:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `context_budget` | `2000` | Context budget |
| `decay_half_life` | `7` | Decay half life |
| `dedup_threshold` | `0.85` | Dedup threshold |
| `min_content_length` | `50` | Min content length |
| `namespace` | `"default"` | Namespace |
| `scope_keys` | `["tenant_id", "user_id", "agent_name"]` | Scope keys |
| `session_scope` | `false` | Session scope |
| `sensitive_policy` | `"redact"` | Sensitive policy |
| `sensitive_patterns` | `["[\\w.\\-+]+@[\\w.\\-]+\\.[A-Za-z]{2,}", "\\b(?:\\+?\\d[\\d\\s\\-()]{7,}\\d)\\b", "\\b\\d{13,19}\\b"]` | Sensitive patterns |
| `max_memories` | `10000` | Max memories |
| `ttl_days` | `0` | TTL days |
| `auto_extract` | `true` | Auto extract |

## Tools and dependencies

Declared tools: `memory_add`, `memory_add_fact`, `memory_add_lesson`, `memory_search`, `memory_list`, `memory_delete`, `memory_export`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

For persistence across Agent lifetimes, supply `HostServices(kv_store=...)` to `create_host`. Without a KV store, records stay in the plugin instance; enabling this plugin alone does not make memory durable. Injected stores remain host-owned, and a failed store operation is not replaced with an in-memory write.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before initializing the Agent behavior; the manifest does not choose a model or provider.

## Identity and restored runs

Long-term records are shared only within the configured `namespace` and `scope_keys`. `session_scope` adds the session ID. Each scope owns its loaded records, statistics and retrieval index. Identity components containing `%`, `|`, `=` or `:` use escaped keys; records with ambiguous unescaped owners must be verified by the host before migration.

Parallel POR steps and resumed executions retain their parent run's resolved memory scope. This plugin requires persisted scope metadata: a checkpoint without `plugin_scopes.memory` is rejected before hooks or model calls. Supplying identity fields at resume does not invent the missing original owner. Stored identity identifies records; the host still authorizes access.

Resetting conversation history does not erase long-term memory. Hosts requiring data erasure must also apply their retention rules to memory stores and recall indexes. See [session reset](../../../../../docs/SDK.md#会话重置与持久化归属).

## Model extraction format

Memory extraction returns a JSON array. Each item requires nonblank string `content`; optional `type` defaults to `"fact"`, and optional numeric `importance` defaults to `0.5` within `0..1`; no facts means `[]`. Code fences, surrounding explanations, malformed entries and score rescaling are outside this protocol and are rejected.

## Host boundary

Register `MemoryPlugin` from `axc_agent_engine.host` and inject the host's `KVStore` through `HostServices(kv_store=...)`. There is no separate memory host facade or injectable `MemoryService`: the scoped service, retrieval index and extraction prompt are private implementation details. Examples provide responses using the extraction format above or disable automatic extraction; they do not import the prompt text. For host-owned persistence lifecycle and deletion, use the store's public API.

Malformed persisted memory creation timestamps raise during loading; the plugin never treats them as newly created or silently exempts them from expiry. Correct the stored record before retrying.

Automatic extraction requires a utility model and fails if none is available; it never stores the raw conversation as a substitute. Manual importance values must be finite numbers in `0..1`. The plugin maintains only its scoped memory/BM25 index; it has no separate private graph backend or alternate memory-store injection path. Failed persistent writes invalidate the local cache before a later run reloads the authoritative store. A failed delete retains the local record. Capacity/expiry changes rebuild retrieval indexes, and importance/decay weighting affects ranking before layer fusion.

Stored records require their original `id`, `layer`, nonblank `content`, and valid `created_at`; missing or corrupt values fail without inventing identity or creation time. `decay_half_life` must be positive; budgets, minimum content length, capacity, and TTL must be non-negative; `dedup_threshold` must be finite and within `0..1`. Invalid configuration fails during initialization.
