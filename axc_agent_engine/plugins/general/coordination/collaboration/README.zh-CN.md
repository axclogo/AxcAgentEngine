# collaboration

[English](README.md)

## 用途

委派和查询契约任务，等待结果并发布任务产物。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, CollaborationPlugin

registry = PluginRegistry()
registry.register_plugin(CollaborationPlugin)
```

```yaml
plugins:
  collaboration:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `allowed_agents` | `[]` | 允许委派的 Agent；空列表表示不限制。 |
| `denied_agents` | `[]` | 禁止委派的 Agent。 |
| `expose_agent_list` | `true` | 是否提供 agent_list。 |

## 工具与依赖

声明工具：`reconcile_task`, `agent_list`, `delegate_task`, `inspect_task`, `wait_task`, `cancel_task`, `publish_task_artifact`

声明的运行时服务（清单的 `requires`）：`TASKS`。内核在加载时校验服务，并保持依赖直到插件关闭。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 运行时依赖

必须先通过 `create_host(runtime_plugins=(task_runtime_plugin(resources),))` 挂载任务服务，
再初始化本插件。任务存储、产物存储和独立验收器由宿主提供。通过任务插件公开的 `TASKS` 服务契约
取得运行时；缺少服务直接报错。行为清单未声明硬插件依赖不代表任务服务可省略。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主入口

从 `axc_agent_engine.host` 导入并注册 `CollaborationPlugin`。本插件无需宿主实现额外的插件专属接口，也没有第二个 `host.py` 导入入口。按上文配置声明参数并注入主门面已有资源；不要导入实现或提示词。资源所有权与 Agent/Task 公共操作仍归主宿主入口。

模型传入的非法 `wait_task.timeout_seconds` 在开始等待前返回可纠正工具错误；宿主配置错误与任务服务异常仍直接传播。
