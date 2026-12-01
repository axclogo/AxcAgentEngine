# graph

[English](README.md)

## 用途

按配置策略检索和修改宿主挂载的实体关系图。

## 注册与配置

```python
from axc_agent_engine.plugins.graph.plugin import GraphPlugin

registry.register(GraphPlugin)
```

```yaml
plugins:
  graph:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `sources` | `[]` | 图谱数据源路径列表。 |
| `namespace` | `"default"` | 图谱命名空间。 |
| `allow_writes` | `true` | 是否允许 upsert 实体和关系。 |
| `allow_deletes` | `true` | 是否允许删除实体和关系。 |
| `allowed_entity_types` | `[]` | 允许写入的实体类型列表。 |
| `denied_entity_types` | `[]` | 禁止写入的实体类型列表。 |
| `allowed_relation_types` | `[]` | 允许写入的关系类型列表。 |
| `denied_relation_types` | `[]` | 禁止写入的关系类型列表。 |
| `max_entities` | `100000` | 图谱最大实体数量。 |
| `max_relations` | `500000` | 图谱最大关系数量。 |
| `max_depth` | `3` | 图谱搜索最大深度。 |
| `default_limit` | `20` | 列表和搜索默认返回数量。 |
| `max_limit` | `100` | 列表和搜索最大返回数量。 |
| `max_name_length` | `256` | 实体和关系名称最大长度。 |
| `max_description_length` | `4000` | 实体和关系描述最大长度。 |
| `max_result_bytes` | `256000` | 超过该字节数的图谱结果会尝试外部化。 |
| `include_metadata` | `true` | 结果中是否包含 metadata。 |
| `audit` | `true` | 是否记录图谱写操作审计。 |

## 工具与依赖

声明工具：`graph_search`, `graph_upsert_entity`, `graph_upsert_relation`, `graph_get_entity`, `graph_get_relation`, `graph_list_entities`, `graph_delete_entity`, `graph_list_relations`, `graph_delete_relation`, `graph_status`, `graph_reload_sources`, `graph_export`

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
