# human_in_the_loop

[English](README.md)

## 用途

为工具调用和结果核对提案请求人工输入或审批。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, HumanInTheLoopPlugin

registry = PluginRegistry()
registry.register_plugin(HumanInTheLoopPlugin)
```

```yaml
plugins:
  human_in_the_loop:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `risk_threshold` | `"dangerous"` | 达到该风险等级时请求人工审批。 |
| `approval_timeout` | `300` | 等待工具人工审批的秒数。 |
| `ask_human_timeout` | `60` | 等待问题回复的秒数；超时后返回 skipped 指引。 |
| `auto_approve` | `[]` | 无需审批的工具名列表。 |
| `ask_human` | `true` | 是否暴露 ask_human 工具。 |

## 工具与依赖

声明工具：`ask_human`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

行为清单要求 `RISK_CLASSIFIER` 与 `TOOL_PREVIEW`。宿主通过 `RunOptions(interaction_channel=channel)` 传入 `InteractionChannel`，收到请求后使用 `channel.reply_to_request(request_id, reply={"approved": True})` 或 `reply={"answer": "..."}` 回复。缺少通道或审批超时会拒绝需要审批的调用，不会默认批准；提问缺少通道时返回工具错误，提问超时则返回可持久化的 `skipped` 指引，让 Agent 继续无关工作并在最终汇报中列出未决事项。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `HumanInTheLoopPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

每个 ApprovalRequest 必带 risk_level：safe、moderate、dangerous 或 blocked。插件以工具声明风险为基线，通过 RISK_CLASSIFIER 按实际工具名和参数分类；官方分类器依据参数及 shell 规则提升等级。阈值与 auto_approve 决定是否发出请求。审批不授予能力、不解除其他策略禁止。InteractionChannel 在发布前拒绝缺失/非法等级，分类器非法等级也直接报错。

同时启用 `risk_guard` 时，审批使用自定义规则提升后的本次调用有效风险，仍遵循已配置的自动批准名单和阈值。其他并发调用保留各自的风险与审批状态。
