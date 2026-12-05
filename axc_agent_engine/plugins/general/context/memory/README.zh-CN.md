# memory

[English](README.md)

## 用途

按作用域提取、保存和召回事实，应用隐私与衰减策略。

## 注册与配置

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

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `context_budget` | `2000` | 注入记忆上下文的字符预算。 |
| `decay_half_life` | `7` | 记忆重要性衰减半衰期天数。 |
| `dedup_threshold` | `0.85` | 内容相似度达到该阈值时视为重复。 |
| `min_content_length` | `50` | 自动提取记忆时的最小内容长度。 |
| `namespace` | `"default"` | 记忆命名空间。 |
| `scope_keys` | `["tenant_id", "user_id", "agent_name"]` | 从执行 metadata 中取作用域的 key 列表。 |
| `session_scope` | `false` | 是否把 session_id 纳入记忆作用域。 |
| `sensitive_policy` | `"redact"` | 敏感内容处理策略。 |
| `sensitive_patterns` | `["[\\w.\\-+]+@[\\w.\\-]+\\.[A-Za-z]{2,}", "\\b(?:\\+?\\d[\\d\\s\\-()]{7,}\\d)\\b", "\\b\\d{13,19}\\b"]` | 自定义敏感信息正则列表。 |
| `max_memories` | `10000` | 内存缓存中保留的最大记忆数量。 |
| `ttl_days` | `0` | 记忆过期天数，0 表示不过期。 |
| `auto_extract` | `true` | 是否在轮次结束时自动提取记忆。 |

## 工具与依赖

声明工具：`memory_add`, `memory_add_fact`, `memory_add_lesson`, `memory_search`, `memory_list`, `memory_delete`, `memory_export`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

跨 Agent 生命周期持久化须通过 `create_host(services=HostServices(kv_store=...))` 注入存储。未提供 KV 存储时记录只保留在插件实例中，启用插件本身不代表记忆已持久化。注入存储归宿主持有，存储操作失败不会改用内存写入掩盖错误。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须在 Agent 行为初始化前挂载模型服务提供者；清单不选择模型或提供者。

## 身份范围与恢复

长期记录只在配置的 `namespace` 和 `scope_keys` 范围内共享，`session_scope` 会把会话 ID 加入范围。每个范围拥有独立加载的记录、统计和检索索引。包含 `%`、`|`、`=` 或 `:` 的身份分量使用转义键；归属不明确的未转义旧记录必须先由宿主确认所有者，再迁移。

并行 POR 步骤与恢复执行继承父运行已经解析的记忆范围。本插件要求保存范围元数据：检查点缺少 `plugin_scopes.memory` 时，在 hook 或模型调用前报错；恢复时补传身份字段不能替代缺失的原始归属。持久化身份用于定位记录，访问授权仍由宿主决定。

清空对话历史不等于删除长期记忆。要求数据删除时，宿主还需对记忆存储和召回索引执行保留策略。见[会话重置](../../../../../docs/SDK.md#会话重置与持久化归属)。

## 模型提取格式

记忆提取返回 JSON 数组，每项必需包含非空白字符串 `content`；可选字符串 `type` 默认为 `"fact"`，可选数值 `importance` 默认为 `0.5` 且须在 `0..1` 范围内；没有事实时返回 `[]`。代码围栏、额外解释、错误条目和分数重缩放不属于该协议，会明确报错。

## 宿主边界

从 `axc_agent_engine.host` 注册 `MemoryPlugin`，通过 `HostServices(kv_store=...)` 注入宿主的 `KVStore`。不另设记忆宿主门面，也没有可注入的 `MemoryService`；作用域服务、检索索引和提取提示词均属于私有实现。示例按上述提取格式提供模型响应，或关闭自动提取，不导入提示词正文。宿主通过存储的公开接口管理持久化资源生命周期与数据删除。

持久化记忆的创建时间格式错误会在加载时直接报错，不再伪装为新记忆或静默豁免过期；宿主修正记录后重试。

自动提取需要辅助模型，缺失时直接失败，不把原始对话当作提取结果保存。手动设置的重要度必须是 `0..1` 内的有限数值。插件仅维护自身作用域的记忆与 BM25 索引，不另设私有图谱后端或另一套记忆存储注入入口。持久写入失败会使本地缓存失效，后续运行重新加载权威存储；删除失败保留本地记录。容量与过期清理会重建检索索引，重要度及衰减权重在分层融合前参与排序。

持久化记录必须包含原始 `id`、`layer`、非空 `content` 与合法 `created_at`，缺失或损坏直接报错，不补造身份和创建时间。`decay_half_life` 必须大于零；预算、最小内容长度、容量和 TTL 不得为负；`dedup_threshold` 必须是 `0..1` 内的有限数值。配置错误在初始化时失败。
