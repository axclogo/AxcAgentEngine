# knowledge

[中文](README.zh-CN.md)

## Purpose

Retrieve host-mounted knowledge using filtering, hybrid search and optional reranking.

## Registration and configuration

```python
from axc_agent_engine.plugins.knowledge.plugin import KnowledgePlugin

registry.register(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `sources` | `[]` | Sources |
| `chunk_size` | `512` | Chunk size |
| `chunk_overlap` | `50` | Chunk overlap |
| `namespace` | `""` | Namespace |
| `filters` | `{}` | Filters |
| `candidate_k` | `30` | Candidate K |
| `include_trace` | `false` | Include trace |
| `metadata` | `{}` | Metadata |
| `rerank` | `{}` | Rerank |
| `query_rewrite` | `{}` | Query rewrite |

## Tools and dependencies

Declared tools: `knowledge_search`

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before registering this plugin; the manifest does not choose a model or provider.
