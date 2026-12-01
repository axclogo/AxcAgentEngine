# compress

[English](README.md)

## 用途

管理上下文预算、近期历史、摘要、召回与必须保留的工具回执。

## 注册与配置

```python
from axc_agent_engine.plugins.compress.plugin import CompressPlugin

registry.register(CompressPlugin)
```

```yaml
plugins:
  compress:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `tool_result` | `{}` | 工具结果内联和外部化阈值。 |
| `recent_window` | `{}` | 保留最近轮次的原始上下文窗口。 |
| `context_window` | `{}` | 输入上下文打包预算。 |
| `summary` | `{}` | 会话摘要触发和长度控制。 |
| `file_restore` | `{}` | 摘要场景下恢复最近读取文件片段。 |
| `tool_summary` | `{}` | 聚合工具观察并生成摘要。 |
| `durable_tools` | `{}` | 压缩后仍必须保留的关键工具结果。 |
| `recall` | `{}` | 从资源或历史消息召回相关上下文。 |
| `boundary` | `{}` | 跨轮次保存摘要、缓存和压缩边界。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须先挂载模型服务提供者再注册该插件；清单不选择模型或提供者。

## 外部召回资源契约

显式挂载的召回资源同时实现 `search(query, top_k=...)` 与 `add_texts(texts, metadata)`，方法可以同步返回或返回 awaitable。搜索结果是映射列表，包含字符串 `text`、数值 `score` 和可选映射 `metadata`；外部条目必须有匹配的 `metadata.scope` 才能召回。

配置外部资源即选择该实现，空结果或错误不会触发本地召回替代；禁用 recall 时不访问资源。命名边界归对应 Agent 和会话所有，匿名调用使用本次运行的边界状态。
