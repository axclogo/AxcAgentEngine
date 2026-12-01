# reflexion

[English](README.md)

## 用途

在配置的轮次之后加入模型辅助反思。

## 注册与配置

```python
from axc_agent_engine.plugins.reflexion.plugin import ReflexionPlugin

registry.register(ReflexionPlugin)
```

```yaml
plugins:
  reflexion:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `start_after_round` | `3` | 从该轮次后开始反思。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须先挂载模型服务提供者再注册该插件；清单不选择模型或提供者。
