# react

[English](README.md)

## 用途

按轮驱动模型和工具，直到完成或明确停止。

## 注册与配置

```python
from axc_agent_engine.plugins.react.plugin import ReActPlugin

registry.register(ReActPlugin)
```

```yaml
plugins:
  react:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

无插件专有配置项。

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

行为插件通过 `required_services` 声明 `MODEL_TURN`。运行时提供者 [service.py](service.py) 发布
`MODEL_TURN`、`REACT_LOOP_FACTORY`、`REACT_STEP_FACTORY`，依赖 `TOOL_EXECUTOR`。
官方组合显式选择该提供者。POR 和任务编排通过公共服务键使用能力，不直接导入 ReAct 实现类。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

`runtime` 入口提供共享执行服务，`behavior` 入口配置 Agent 行为。两者属于同一插件包，使用统一清单格式，但分别声明各自的依赖。
