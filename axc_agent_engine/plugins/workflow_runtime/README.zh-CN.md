# 工作流执行

通过 `WORKFLOW_FACTORY` 提供明确选择的内存工作流实现。替换此服务即可选择其他工作流后端。

这是官方运行时组合选择的内核服务插件，不是 Agent YAML 行为插件。

从 `axc_agent_engine.plugins.workflow_runtime.plugin` 导入 `plugin`，通过 `Kernel.mount_sync()` 装配。有依赖的插件须与其提供者一起装配，或先装配所需服务。

`agent_runtime` 必须满足全部声明依赖；完整默认组合见 `bundles.default.runtime_plugins()`。自定义提供者发布相同服务键，缺少依赖立即报错。

Engine 持有自己的子内核作用域。关闭时释放插件注册的副作用，不关闭宿主注入的父内核。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主选择 Burr 后端

安装 `workflow` 扩展后，通过 `HostServices` 显式传入工厂。仅安装依赖不会替换默认的内存后端。工厂为每个 Agent 创建工作流运行时；它本身不提供持久化检查点，跨进程恢复仍须注入宿主持有的检查点存储。

```python
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.plugins.workflow_runtime.workflow.factory import create_workflow_runtime

engine = create_agent_host(
	services=HostServices(workflow_runtime_factory=lambda: create_workflow_runtime(prefer_burr=True)),
)
```
