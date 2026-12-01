# Agent 运行插件

本插件实现 `AgentHost`、Agent 执行、请求驱动、行为插件加载和运行生命周期。实际实现均位于本目录，内核不包含 Agent 行为。

发布 `AGENT_HOST_FACTORY`、`AGENT_FACTORY` 和 `EXECUTOR_FACTORY`。模型调用、会话、消息存储、工具及工作流均通过声明的服务依赖提供。公共数据结构和操作协议位于 `extensions/`。

官方组合通过 `bundles.default.create_agent_host()` 显式创建。自定义组合先在 `Kernel` 装配选定的运行插件，再请求 `AGENT_HOST_FACTORY`。`AgentHost` 必须接收专属内核并管理其生命周期；`Agent` 必须接收已装配的资源作用域。两个实现都不选择默认组合，也不补齐缺少的服务。

每个行为插件持有独立的声明式服务作用域。关闭时先停止运行，再关闭行为插件，最后释放工具注册资源。清理失败保留资源归属，允许后续重试。`create_agent()` 创建的独立 Agent 还会释放该组合分配的运行时。

持久化、外部模型客户端、凭证等资源仍由宿主管理。Agent YAML 只声明行为配置。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

`runtime` 入口发布 Agent 构造服务。每个宿主在自身作用域中挂载 `host` 入口，发布 `runtime.agent_lookup`，并声明所消费的工厂服务。两个入口均读取本插件清单。
