# graph

[中文](README.zh-CN.md)

## Purpose

Search and edit a host-mounted entity/relation graph under configured policies.

## Registration and configuration

```python
from axc_agent_engine.plugins.graph.plugin import GraphPlugin

registry.register(GraphPlugin)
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

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
