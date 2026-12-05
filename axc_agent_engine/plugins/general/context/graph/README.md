# graph

[中文](README.zh-CN.md)

## Purpose

Search and edit a host-mounted entity/relation graph under configured policies.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, GraphPlugin

registry = PluginRegistry()
registry.register_plugin(GraphPlugin)
```

```yaml
plugins:
  graph:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `sources` | `[]` | Sources |
| `namespace` | `"default"` | Namespace |
| `allow_writes` | `true` | Allow writes |
| `allow_deletes` | `true` | Allow deletes |
| `allowed_entity_types` | `[]` | Allowed entity types |
| `denied_entity_types` | `[]` | Denied entity types |
| `allowed_relation_types` | `[]` | Allowed relation types |
| `denied_relation_types` | `[]` | Denied relation types |
| `max_entities` | `100000` | Max entities |
| `max_relations` | `500000` | Max relations |
| `max_depth` | `3` | Max depth |
| `default_limit` | `20` | Default limit |
| `max_limit` | `100` | Max limit |
| `max_name_length` | `256` | Max name length |
| `max_description_length` | `4000` | Max description length |
| `max_result_bytes` | `256000` | Max result bytes |
| `include_metadata` | `true` | Include metadata |
| `audit` | `true` | Audit |

## Tools and dependencies

Declared tools: `graph_search`, `graph_upsert_entity`, `graph_upsert_relation`, `graph_get_entity`, `graph_get_relation`, `graph_list_entities`, `graph_delete_entity`, `graph_list_relations`, `graph_delete_relation`, `graph_status`, `graph_reload_sources`, `graph_export`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

Mount the host graph store with `await template.instantiate(models=..., mounts={"graph.store": store})` (or supply it in `create_host(resources=...)`). Enabling the plugin without this resource fails during Agent initialization; YAML `sources` does not replace the store. The plugin does not close the host store.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host API

Use `axc_agent_engine.plugins.general.context.graph.host` for `GraphStore`, `GraphSearchResult`, `InMemoryGraphStore`,
`GraphConfig`, `GraphService` and `GraphWriteRejected`. Implementation modules are private; no old import aliases remain.

```python
from axc_agent_engine.plugins.general.context.graph.host import GraphConfig, GraphService, InMemoryGraphStore

store = InMemoryGraphStore()
service = GraphService(GraphConfig(), store)
service.upsert_relation({"source": "Alice", "target": "Acme", "relation_type": "WORKS_AT"})
agent = await template.instantiate(models=models, mounts={"graph.store": store})
```

`GraphStore` is a synchronous protocol. The reference implementation is explicitly selected in memory, not a
persistent database. The host owns it; closing an Agent does not discard its records. Entity/relation IDs are
unique for the lifetime of that store, including delete/reinsert operations. Exported dictionaries copy the
outer metadata dictionary; arbitrary nested metadata remains host-owned. `GraphSearchResult` holds an entity
dictionary and its relation dictionaries.

| Store method | Result and effects |
| --- | --- |
| `upsert_entity(name, entity_type="concept", aliases=None, **metadata)` | Entity dictionary; trims names, rejects empty names with `ValueError`, resolves matching names/aliases by type, updates mentions/metadata or inserts |
| `upsert_relation(source, target, relation_type="RELATED_TO", description="", source_memory_id="", **metadata)` | Relation dictionary; rejects either empty endpoint with `ValueError` before writing, then upserts endpoints and the directed typed relation |
| `get_entity(id)` / `get_relation(id)` | Record dictionary or `None` when missing; these graph-specific getters are optional lookups |
| `find_entity(name, entity_type="concept", aliases=None)` | Read-only exact upsert resolution, record or `None`; required of every implementation |
| `list_entities(limit=100, offset=0)` / `list_relations(entity_id=None, limit=100, offset=0)` | List of records in insertion order; `None` relation filter means all endpoints |
| `delete_entity(id)` / `delete_relation(id)` | `bool` indicating removal; deleting an entity removes incident relations, missing returns `False` |
| `entity_count()` / `relation_count()` | Exact `int` record counts, no writes; required of every store implementation |
| `search(query, depth=1, limit=5)` | `list[GraphSearchResult]`; keyword/name matching plus relation expansion, no writes |
| `search_entities(query, limit=5)` / `relations_for(entity_id, limit=10)` | Reference-store convenience queries returning lists; missing yields an empty list |

`find_entity` and `upsert_entity` use the same matching rules: normalize case and whitespace in names/aliases;
`concept` lookup accepts an existing type, while a specific type must match. Looking up an entity does not increase mentions.
Direct reference-store pagination uses Python slicing; it does not perform the tool layer's input validation.
Host custom stores retain their own IO/error behavior; the protocol does not wrap failures.

`GraphConfig(...)` is an immutable configuration value. `from_dict(config)` accepts the plugin configuration
keys above (including `audit` for `audit_enabled`) and rejects non-integer bounded settings with `ConfigError` and out-of-range values with `ValueError`;
it does not load sources. `GraphService(config, store)` requires an explicit store (`None` raises `ValueError`)
and immediately imports configured sources into that store. Import is not transactional: earlier records can
remain if a later record fails. Missing/invalid source records raise `ValueError`; file read/decoding errors propagate.
Each nonblank JSONL line must be an object; malformed JSON, non-object values and unknown records raise `ValueError` with the source path and line number.

| Service method | Result, errors and effects |
| --- | --- |
| `upsert_entity(args)` / `upsert_relation(args)` | Prepared record dictionaries; applies configured text bounds, namespace, type policy and capacities; invalid names/types/capacity raise `GraphWriteRejected` before that write |
| `get_entity(id)` / `get_relation(id)` | Record dictionary or `None`; optionally removes metadata from the returned view |
| `list_entities(args)` / `list_relations(args)` | `(rows, limit, offset)`; read queries using configured pagination bounds |
| `search(query, depth_value, limit_value)` | `(payload, limit)`; read search, with bounded depth/limit and configured metadata visibility |
| `delete_entity(id)` / `delete_relation(id)` | `bool`; delegates removal to the mounted store |
| `inject_context(topic)` | Read-only context `str`, empty when topic/results are empty |
| `load_sources()` / `reload_sources(clear_existing=False)` | `None`; import configured records; `clear_existing=True` raises `ValueError` rather than replacing the host store |
| `read_source(path)` | `(entities, relations)` lists; reads JSONL, invalid JSON/records raise `ValueError`, IO errors propagate |
| `export_payload()` / `status_payload()` / `metadata_payload(action)` | Dictionaries describing records/status/action; queries may propagate host store failures |
| `entity_count()` / `relation_count()` | `int`; exact counts delegated to the store protocol; no access to backend collection attributes |
| `validate_entity_type(type)` / `validate_relation_type(type)` | Error text, or empty string for allowed types; no write |
| `limit(value)` / `page(args)` | Bounded `int` / `(limit, offset)`; non-integer values raise `ConfigError` |

Relation writes resolve endpoints before mutation: new endpoints must satisfy the `concept` type policy and entity capacity.
A self-relation needs one new entity; existing entities and relations can be updated at capacity. Import and tools use these
same service methods. A rejected relation creates no endpoints; source import as a whole remains nontransactional.
`GraphWriteRejected.code` identifies the refusal (`graph.entity_limit`, `graph.relation_limit`,
`graph.entity_type_denied`, `graph.relation_type_denied`, or `graph.write_rejected`).

The service is an explicit host operation layer: capability authorization and `allow_writes`/`allow_deletes`
tool availability checks belong to the Agent tool layer. Direct host service calls do not impersonate tool
permission checks. Regression: `tests/acceptance/test_graph_sessions_host.py` and `tests/plugins/test_graph_store.py`.

Inline graph search and list/export results expose complete JSON records to the model, including IDs and relations. Name/alias/type and description length limits are enforced before writes; overlong text raises `GraphWriteRejected` instead of being truncated. A zero description limit omits descriptions. Reloading configured sources propagates IO and provider failures; `clear_existing: true` is rejected because the mounted store belongs to the host.

Small results expose complete JSON records. Externalized results expose their artifact ID, size and read instructions instead of re-inlining the full JSON; the artifact retains all records.
