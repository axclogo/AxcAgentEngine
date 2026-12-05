# repetition_guard

[English](README.md)

## 用途

检测重复调用、工具结果与回复，并执行配置的次数限制。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, RepetitionGuardPlugin

registry = PluginRegistry()
registry.register_plugin(RepetitionGuardPlugin)
```

```yaml
plugins:
  repetition_guard:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `rules` | `[{"type": "same_call", "limit": 3}, {"type": "same_tool", "limit": 20}, {"type": "total_tool", "limit": 100}]` | 重复检测规则列表。 |
| `enable_text_repetition` | `true` | 是否检测 LLM 文案和工具结果文本重复。 |
| `tool_allowlist` | `[]` | 只对这些工具启用重复检测；为空表示所有工具。 |
| `tool_overrides` | `{}` | 按工具名覆盖 same_call/same_tool/total_tool 阈值。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `RepetitionGuardPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

规则必须声明受支持的 `type`，显式 `limit` 及工具覆盖值必须为非负整数。`same_call` 和 `same_tool` 统计连续调用，`total_tool` 统计当前运行中该工具的累计调用；零上限立即拒绝对应工具调用。文本模式统计连续匹配，未匹配会重置计数。
