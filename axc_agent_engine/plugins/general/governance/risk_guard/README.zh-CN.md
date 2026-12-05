# risk_guard

[English](README.md)

## 用途

在执行工具前应用配置的风险规则。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, RiskGuardPlugin

registry = PluginRegistry()
registry.register_plugin(RiskGuardPlugin)
```

```yaml
plugins:
  risk_guard:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `rules` | `[]` | 自定义风险规则列表。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

独立的 `runtime` 入口发布 `RISK_CLASSIFIER` 与 `SHELL_RISK_CLASSIFIER`。只注册 `RiskGuardPlugin` 行为类不会挂载这些服务；官方宿主组合显式选择运行时提供者。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

`runtime` 入口提供共享执行服务，`behavior` 入口配置 Agent 行为。两者属于同一插件包，使用统一清单格式，但分别声明各自的依赖。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `RiskGuardPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

配置规则以工具声明风险为基线，提升当前单次调用的有效风险。人工审批、能力策略、审计和追踪均使用该等级，不修改注册表中的工具定义，也不污染其他并发调用。命中 blocked 时立即拒绝。非法静态风险等级直接报错，不视为安全。
