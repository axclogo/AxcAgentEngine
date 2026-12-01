# knowledge

[English](README.md)

## 用途

通过过滤、混合检索与可选重排查询宿主挂载的知识资源。

## 注册与配置

```python
from axc_agent_engine.plugins.knowledge.plugin import KnowledgePlugin

registry.register(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `sources` | `[]` | 本地知识源路径列表。 |
| `chunk_size` | `512` | 知识文档切块最大字符数。 |
| `chunk_overlap` | `50` | 相邻切块的重叠字符数。 |
| `namespace` | `""` | 知识库命名空间。 |
| `filters` | `{}` | 默认检索过滤器。 |
| `candidate_k` | `30` | 混合检索候选数量。 |
| `include_trace` | `false` | 检索结果是否默认包含 trace 信息。 |
| `metadata` | `{}` | 导入知识源时附加的默认 metadata。 |
| `rerank` | `{}` | 检索结果重排配置。 |
| `query_rewrite` | `{}` | 查询改写配置。 |

## 工具与依赖

声明工具：`knowledge_search`

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须先挂载模型服务提供者再注册该插件；清单不选择模型或提供者。
