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
| `self_check.enabled` | `false` | 提问和人工审批前是否要求 Agent 自检。 |
| `self_check.guideline` | `""` | 本 Agent 的询问准则；开启自检时必填且不能为空白。 |

## 工具与依赖

声明工具：`ask_human`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

行为清单要求 `RISK_CLASSIFIER` 与 `TOOL_PREVIEW`。宿主通过 `RunOptions(interaction_channel=channel)` 传入 `InteractionChannel`，收到请求后使用 `channel.reply_to_request(request_id, reply={"approved": True, "decision_source": "human"})` 或 `reply={"answer": "..."}` 回复。缺少通道或审批超时会拒绝需要审批的调用，不会默认批准；提问缺少通道时返回工具错误，提问超时则返回可持久化的 `skipped` 指引，让 Agent 继续无关工作并在最终汇报中列出未决事项。

### 人工交互自检

自检按 Agent 配置，默认关闭。插件不内置检查条目，`self_check.guideline` 就是本 Agent 的完整询问准则。

Agent 发起 `ask_human` 时，首次调用返回 `status="self_check_required"`、准则、问题和一次性 `self_check_token`，不向人发布问题。Agent 按准则检查后，必须带该编号再次调用 `ask_human`。有效编号只消费一次并发布问题；无效、重复或跨运行编号返回 `tool.invalid_self_check_token`。

审批由宿主先判断是否交给人。需要自检时回复 `{"approved": false, "decision_source": "strategy", "self_check_required": true}`；通道发出 `reason="self_check_required"` 的 `request_closed`，工具返回带准则的可纠正错误 `tool.self_check_required`。Agent 必须在下一轮回复中写清要做什么、为什么、有什么影响，再以相同工具名和参数重新发起。下一次审批请求携带 `explanation` 和 `self_checked=true`；说明为空时返回 `tool.self_check_explanation_required`，不发布审批。

开启自检时，审批回复必须带 `decision_source="human"` 或 `decision_source="strategy"`。人决定的回复只接受已自检请求；策略自动决定可以不经过自检。自动批准的工具和人工发起的手动调用绕过自检。任务核对审批使用同一工具管线，也遵循这些规则。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `HumanInTheLoopPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

每个 ApprovalRequest 必带 risk_level：safe、moderate、dangerous 或 blocked。插件以工具声明风险为基线，通过 RISK_CLASSIFIER 按实际工具名和参数分类；官方分类器依据参数及 shell 规则提升等级。阈值与 auto_approve 决定是否发出请求。审批不授予能力、不解除其他策略禁止。InteractionChannel 在发布前拒绝缺失/非法等级，分类器非法等级也直接报错。

同时启用 `risk_guard` 时，审批使用自定义规则提升后的本次调用有效风险，仍遵循已配置的自动批准名单和阈值。其他并发调用保留各自的风险与审批状态。
