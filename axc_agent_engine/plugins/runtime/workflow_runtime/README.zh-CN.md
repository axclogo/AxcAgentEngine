# 工作流执行

通过 `WORKFLOW_FACTORY` 提供明确选择的内存工作流实现。替换此服务即可选择其他工作流后端。

这是官方运行时组合选择的内核服务插件，不是 Agent YAML 行为插件。

从 `axc_agent_engine.plugins.runtime.workflow_runtime.plugin` 导入 `plugin`，通过 `Kernel.mount_sync()` 装配。有依赖的插件须与其提供者一起装配，或先装配所需服务。

`agent_runtime` 必须满足全部声明依赖；完整默认组合见 `bundles.default.runtime_plugins()`。自定义提供者发布相同服务键，缺少依赖立即报错。

Host 持有自己的子内核作用域。关闭时释放插件注册的副作用，不关闭宿主注入的父内核。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 显式选择工作流

`workflow_runtime_plugin(factory)` 将 `Callable[[], WorkflowRuntime]` 绑定到本包 manifest 声明的 `WORKFLOW_FACTORY` 服务。注册时不调用工厂；每个 Agent 在实例化时调用工厂。必须在挂载运行插件组合前选择提供者；重复或缺失服务直接失败，不会静默替换。`HostServices` 不再接受工作流工厂或 kernel。

需要 Burr 时安装 `workflow` extra 并显式选择；仅安装依赖不会改变官方内存提供者。跨进程恢复仍需通过 `HostServices(checkpoint_store=...)` 注入宿主持久存储，选择后端本身不代表检查点已持久化。

注入检查点存储后，两种后端都严格读取最新检查点：运行不存在时抛 `NotFoundError`，存储异常原样传播。工作流记录为 `FAILED`，不调用执行处理器；解决原因后仍可重新运行或恢复。

```python
from axc_agent_engine.bundles.default import runtime_plugins, runtime_scope
from axc_agent_engine.extensions.runtime_services import AGENT_HOST_FACTORY, WORKFLOW_FACTORY
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.workflow_runtime import workflow_runtime_plugin
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.factory import create_workflow_runtime

workflow = workflow_runtime_plugin(lambda: create_workflow_runtime(prefer_burr=True))
parent = Kernel()
parent.mount_sync(
	[
		*(item for item in runtime_plugins() if WORKFLOW_FACTORY not in item.provides),
		workflow,
	]
)
with runtime_scope(parent) as child:
	host = child.require(AGENT_HOST_FACTORY)(kernel=child)
# Later: await host.close(); await parent.close(). 稍后分别关闭 Host 与父基座。
```

`runtime_scope(parent)` 在失败时通过 `RuntimeInitializationError.close()` 保留子基座清理，不接管父基座。成功退出上下文后子基座继续存活，由 `await host.close()` 释放；关闭父基座也会关闭它的子 Host。注入工厂由调用者拥有，不会被自动关闭。

## 使用情况遥测

`BurrWorkflowRuntime()` 和 `create_workflow_runtime(prefer_burr=True)` 默认关闭本适配器调用触发的 Burr 上报，不依赖环境变量。需要显式开启时，在上述组合中选择此工厂：

```python
from functools import partial

from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime
from axc_agent_engine.plugins.runtime.workflow_runtime import workflow_runtime_plugin

workflow = workflow_runtime_plugin(partial(BurrWorkflowRuntime, telemetry_enabled=True))
```

开关必须是布尔值，只作用于该实例的同步 Burr 调用。适配器将这些调用串行化，并在调用结束后恢复 Burr 原来的进程级设置；异步工作流 handler 不在开关作用域内。不修改环境变量，也不隔离宿主直接发起的其他 Burr 调用。导入 Burr 仍可能读取或创建 `~/.burr.conf`。支持版本、上报内容、配置文件副作用与进程级限制见[安全政策](../../../../docs/SECURITY.md#optional-burr-telemetry)。

## 宿主入口

日常宿主构造、资源协议与运行操作只从 `axc_agent_engine.host` 导入；无需实现额外的插件专属宿主接口。此目录的运行时工厂和服务装配属于插件开发层，不是第二套宿主 API。任务接口使用 `host.tasks`，不直接构造领域运行时。
