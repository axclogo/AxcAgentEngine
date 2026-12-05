# safety

[English](README.md)

## 用途

清洗输入，并按配置检测提示注入或脱敏敏感输出。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, SafetyPlugin

registry = PluginRegistry()
registry.register_plugin(SafetyPlugin)
```

```yaml
plugins:
  safety:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `prompt_injection` | `true` | 是否启用提示注入检测。 |
| `pii_masking` | `false` | 是否对工具输出做敏感信息脱敏。 |
| `input_sanitize` | `true` | 是否清洗用户输入中的标签和过长内容。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `SafetyPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

启用 `pii_masking: true` 后，脱敏先于观测钩子执行，覆盖工具内容中递归出现的字符串值、摘要、`llm_view` 与 `durable_summary`，返回独立结果而不修改供应方对象。受保护的上下文回执不可重写；其内容或记录命中个人信息规则时抛出 `ProviderContractError`，要求在来源处脱敏。字典键、二进制文件和已有附件字节不属于此文本策略，由生产方处理。规则检测属于启发式机制，不构成完整的提示注入或数据泄漏防护边界。
