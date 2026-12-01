# por

[English](README.md)

## 用途

规划工作、执行步骤、观察结果并重规划；任务模式通过任务服务委派。

## 注册与配置

```python
from axc_agent_engine.plugins.por.plugin import PORPlugin

registry.register(PORPlugin)
```

```yaml
plugins:
  por:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `mode` | `"por_first"` | 先规划或在模型输出计划时切换。 |
| `max_parallel_steps` | `4` | 一次最多启动多少个就绪步骤，设为 1 时串行执行。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

行为入口清单要求的运行时接口：`REACT_LOOP_FACTORY`, `REACT_STEP_FACTORY`, `MESSAGE_STORE_FACTORY`, `MODEL_RUN`, `AUXILIARY_MODEL`。内核在加载时校验服务，并保持依赖直到插件关闭。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须先挂载模型服务提供者再注册该插件；清单不选择模型或提供者。

## 取消与恢复

宿主提供检查点存储时，每个已确认的工具轮次会在下次模型调用前保存。共享步骤从已保存的工具回执继续，不重新插入步骤起始提示。并行步骤把隔离消息历史和用量保存在同一策略检查点中；即使恢复时只剩一个并行步骤，也保留其隔离上下文。已完成步骤不会重新执行。

恢复时提交的新输入，在保存的活动步骤完成后进入既有规划边界。尚未合并的步骤续跑状态不能分叉。外部写入已开始却未返回确定结果时，仍禁止自动恢复，须由宿主核对结果；取消不能回滚外部副作用。
