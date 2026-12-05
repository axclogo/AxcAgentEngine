# compress

[English](README.md)

## 用途

管理上下文预算、近期历史、摘要、召回与必须保留的工具回执。

## 注册与配置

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

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须在 Agent 行为初始化前挂载模型服务提供者；清单不选择模型或提供者。

## 外部召回资源契约

显式挂载的召回资源同时实现 `search(query, top_k=...)` 与 `add_texts(texts, metadata)`，方法可以同步返回或返回 awaitable。搜索结果是映射列表，包含字符串 `text`、数值 `score` 和可选映射 `metadata`；外部条目必须有匹配的 `metadata.scope` 才能召回。

配置外部资源即选择该实现，空结果或错误不会触发本地召回替代；禁用 recall 时不访问资源。命名边界归对应 Agent 和会话所有，匿名调用使用本次运行的边界状态。

手动 `agent.compact_session(session_id)` 在摘要或边界持久化已关闭、没有可压缩轮次时抛 `StateConflictError`。未装配压缩插件时抛 `MissingServiceError`；没有已保存边界时，`get_compaction_state` 抛 `NotFoundError`，`find_compaction_state` 返回 `None`。

`system` 与 `developer` 指令在消息规范化、近期轮次筛选、摘要组装和上下文打包中都保留原角色；不会为了满足 token 预算静默丢弃必需指令。

## 宿主 API

注册类 `CompressPlugin` 仍来自主门面。六个专属类型从 `axc_agent_engine.plugins.general.context.compress.host` 导入；通过 `instantiate(..., mounts={"boundaries": store})` 注入，并在配置写 `boundary.resource: boundaries`，召回对应 `recall.resource`。

`CompressionBoundary.to_dict/from_dict` 转换数据，严格字段校验失败抛 Pydantic `ValidationError`，Python 调用参数错误可抛 `TypeError`。边界 `load` 返回独立副本或 `None`，`save` 更新时间并持久化，`delete/clear` 删除单会话/指定 Agent 记录。内存删除幂等；KV 单条删除忽略不存在，clear 为逐条非原子删除。KV 缺失、空持久会话 ID、记录归属不匹配抛 `ValueError`，其他存储异常传播。

`RecallResource.search` 返回 `RecallMatch` 列表或对应 awaitable；`add_texts` 可同步/异步，返回值不使用。命名会话 `metadata.scope` 为 `{agent: agent_name, session: session_id}`，匿名运行额外带 run 身份，只有匹配 scope 的条目进入召回。资源错误不降级本地实现，关闭 Agent 不关闭宿主资源。

上下文选择按完整的 assistant 工具调用批次保留结果，包括旧轮次中需长期保留的结果。本地召回先按相关性排序，再分配令牌预算。`file_restore.max_files: 0` 同时丢弃从已保存边界恢复的文件快照。大型工具结果外置时保留结构化内容和明确指定的模型视图。

`compressed_threshold` 保留既有配置名称，表示低相关度召回的下限；这类条目明确标记为“低相关度召回”，不表示执行了额外模型压缩。摘要仅由持久化压缩边界持有，不保留另一份摘要状态。
