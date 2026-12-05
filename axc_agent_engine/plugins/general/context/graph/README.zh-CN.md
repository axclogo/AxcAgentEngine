# graph

[English](README.md)

## 用途

按配置策略检索和修改宿主挂载的实体关系图。

## 注册与配置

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

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

通过 `await template.instantiate(models=..., mounts={"graph.store": store})` 挂载宿主图存储，也可由 `create_host(resources=...)` 提供。仅在 YAML 启用插件而不注入存储会使 Agent 初始化失败；`sources` 不能代替存储。插件不关闭宿主持有的存储。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主公开接口

统一从 `axc_agent_engine.plugins.general.context.graph.host` 导入 `GraphStore`、`GraphSearchResult`、`InMemoryGraphStore`、
`GraphConfig`、`GraphService` 和 `GraphWriteRejected`。实现模块为私有，不保留旧导入别名。

```python
from axc_agent_engine.plugins.general.context.graph.host import GraphConfig, GraphService, InMemoryGraphStore

store = InMemoryGraphStore()
service = GraphService(GraphConfig(), store)
service.upsert_relation({"source": "Alice", "target": "Acme", "relation_type": "WORKS_AT"})
agent = await template.instantiate(models=models, mounts={"graph.store": store})
```

`GraphStore` 是同步协议。参考实现是宿主显式选择的内存存储，不代表持久数据库；关闭 Agent 不删除宿主记录。
实体和关系 ID 在该存储实例生命周期中保持唯一，删除后新增不会覆盖仍存活的对象。返回字典复制 metadata 外层，
任意嵌套 metadata 仍由宿主管理。`GraphSearchResult` 包含实体字典及相关关系字典。

| 存储方法 | 返回与副作用 |
| --- | --- |
| `upsert_entity(name, entity_type="concept", aliases=None, **metadata)` | 实体字典；去除名称首尾空白，空名称抛 `ValueError`，按类型及名称/别名匹配并更新提及计数和元数据，或新增 |
| `upsert_relation(source, target, relation_type="RELATED_TO", description="", source_memory_id="", **metadata)` | 关系字典；任一端点为空时在写入前抛 `ValueError`，然后更新或创建端点及有向类型关系 |
| `get_entity(id)` / `get_relation(id)` | 记录字典；缺失返回 `None`，这是图接口自身的可选查询语义 |
| `find_entity(name, entity_type="concept", aliases=None)` | 只读且精确复用 upsert 匹配语义，返回记录或 `None`；每个实现都必须提供 |
| `list_entities(limit=100, offset=0)` / `list_relations(entity_id=None, limit=100, offset=0)` | 按插入顺序返回列表；关系过滤为 `None` 时不限制端点 |
| `delete_entity(id)` / `delete_relation(id)` | `bool` 表示是否删除；删除实体同时移除关联边，缺失返回 `False` |
| `entity_count()` / `relation_count()` | 准确的记录总数 `int`，不写入；每个存储实现都必须提供 |
| `search(query, depth=1, limit=5)` | `list[GraphSearchResult]`；按名称/关键词检索并展开关系，不写入 |
| `search_entities(query, limit=5)` / `relations_for(entity_id, limit=10)` | 参考存储的便捷查询，返回列表，缺失为空列表 |

`find_entity` 和 `upsert_entity` 使用相同匹配规则：名称/别名规范化大小写和空白；`concept` 查询允许匹配已有类型，
指定其他类型时必须一致。查询不增加提及计数。直接使用参考存储时，分页沿用 Python 切片语义，不执行工具层参数校验。
宿主自定义存储保留自己的 IO 和异常行为；协议不包装错误。

`GraphConfig(...)` 是不可变配置值；`from_dict(config)` 接受上表插件配置键（`audit` 对应 `audit_enabled`），
有界数值类型错误抛 `ConfigError`，越界抛 `ValueError`，不会加载来源。`GraphService(config, store)` 要求显式存储，`None` 抛
`ValueError`，构造时立即将配置来源导入该存储。导入不是事务：后续记录失败时，先前写入可能保留。
来源缺失/记录非法抛 `ValueError`；文件读取和解码错误原样传播。
JSONL 每个非空行必须是对象；JSON 语法错误、非对象值和未知记录均抛包含来源路径及行号的 `ValueError`。

| 服务方法 | 返回、异常与副作用 |
| --- | --- |
| `upsert_entity(args)` / `upsert_relation(args)` | 包含记录的字典；应用文本上限、namespace、类型和容量规则；名称/类型/容量非法在该写入前抛 `GraphWriteRejected` |
| `get_entity(id)` / `get_relation(id)` | 记录字典或 `None`；按配置隐藏返回视图的 metadata |
| `list_entities(args)` / `list_relations(args)` | `(rows, limit, offset)`；按配置分页边界读取 |
| `search(query, depth_value, limit_value)` | `(payload, limit)`；限定深度/条数并按配置显示 metadata，不写入 |
| `delete_entity(id)` / `delete_relation(id)` | `bool`；将删除交给挂载存储 |
| `inject_context(topic)` | 只读上下文 `str`；空主题/无结果时返回空字符串 |
| `load_sources()` / `reload_sources(clear_existing=False)` | `None`；导入配置来源；`clear_existing=True` 抛 `ValueError`，不替换宿主存储 |
| `read_source(path)` | `(entities, relations)` 列表；读取 JSONL，非法 JSON/记录抛 `ValueError`，IO 错误传播 |
| `export_payload()` / `status_payload()` / `metadata_payload(action)` | 记录、状态或动作字典；查询的宿主存储错误会传播 |
| `entity_count()` / `relation_count()` | `int`；委派存储协议返回准确总数，不读取后端集合属性 |
| `validate_entity_type(type)` / `validate_relation_type(type)` | 错误文本，允许时为空字符串；不写入 |
| `limit(value)` / `page(args)` | 有界 `int` / `(limit, offset)`；非整数值抛 `ConfigError` |

关系写入先解析端点，新端点必须符合 `concept` 类型规则和实体容量。自关系只需一个新实体；已有实体和关系在容量满时
仍可更新。工具与导入共用这些服务方法。拒绝关系写入不产生新端点；整个来源导入仍非事务。
`GraphWriteRejected.code` 表示拒绝原因：`graph.entity_limit`、`graph.relation_limit`、`graph.entity_type_denied`、
`graph.relation_type_denied` 或 `graph.write_rejected`。

该服务是宿主显式操作层。能力授权和 `allow_writes`/`allow_deletes` 工具限制归 Agent 工具层执行；
宿主直接调用服务不等于经过工具授权检查。回归入口：`tests/acceptance/test_graph_sessions_host.py`、`tests/plugins/test_graph_store.py`。

图谱搜索及列表、导出工具的内联结果向模型提供完整 JSON 记录，包括 ID 和关系。名称、别名、类型及描述长度限制在写入前生效；超长文本抛出 `GraphWriteRejected`，不会截断写入。描述长度上限为零时不保存描述。重新加载已配置来源时，IO 和供应方错误直接传播；`clear_existing: true` 被拒绝，因为挂载存储归宿主所有。

小结果向模型提供完整 JSON 记录；大结果外置后只提供制品 ID、大小与读取方式，不重复内联完整 JSON，制品内仍保留全部记录。
