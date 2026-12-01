# 工具注册与执行

提供 `TOOL_REGISTRY_FACTORY` 和 `TOOL_EXECUTOR`。工具执行应用策略、并发限制、钩子、回执及写操作结算。宿主提供工具和外部执行资源。

这是官方运行时组合选择的内核服务插件，不是 Agent YAML 行为插件。

从 `axc_agent_engine.plugins.tool_runtime.plugin` 导入 `plugin`，通过 `Kernel.mount_sync()` 装配。有依赖的插件须与其提供者一起装配，或先装配所需服务。

`agent_runtime` 必须满足全部声明依赖；完整默认组合见 `bundles.default.runtime_plugins()`。自定义提供者发布相同服务键，缺少依赖立即报错。

Engine 持有自己的子内核作用域。关闭时释放插件注册的副作用，不关闭宿主注入的父内核。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
