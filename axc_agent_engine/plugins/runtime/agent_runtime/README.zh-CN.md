# Agent 运行插件

本插件实现 `Host`、Agent 执行、请求驱动、行为插件加载和运行生命周期。实际实现均位于本目录，内核不包含 Agent 行为。

发布 `AGENT_HOST_FACTORY`、`AGENT_FACTORY` 和 `EXECUTOR_FACTORY`。模型调用、会话、消息存储、工具及工作流均通过声明的服务依赖提供。公共数据结构和操作协议位于 `extensions/`。

官方组合通过 `axc_agent_engine.host.create_host()` 显式创建。自定义装配通过 `bundles.default.runtime_scope(parent)` 创建隔离子基座，从子基座取得 `AGENT_HOST_FACTORY` 并显式传入 `kernel=child`。成功退出装配上下文后由 Host 拥有子基座；失败时 `RuntimeInitializationError` 保留清理句柄，可等待并重试关闭，父基座始终由调用者拥有。`HostServices` 不包含 kernel 或工作流工厂；工作流由声明的 `WORKFLOW_FACTORY` 服务提供。

`Host` 必须接收专属内核并管理其生命周期；`Agent` 必须接收已装配的资源作用域。两个实现都不选择默认组合，也不补齐缺少的服务。

每个行为插件持有独立的声明式服务作用域。关闭时先停止运行，再关闭行为插件，最后释放工具注册资源。清理失败保留资源归属，允许后续重试。`create_agent()` 创建的独立 Agent 还会释放该组合分配的运行时。

持久化、外部模型客户端、凭证等资源仍由宿主管理。Agent YAML 只声明行为配置。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

`runtime` 入口发布 Agent 构造服务。每个宿主在自身作用域中挂载 `host` 入口，发布 `runtime.agent_lookup`，并声明所消费的工厂服务。两个入口均读取本插件清单。

`host.load_agent_template(path)` 在 YAML 文件不存在时抛带路径的 `NotFoundError`。YAML 语法或配置格式错误仍抛 `ConfigError` 或 `SchemaError`，不会替换成默认配置。

输入提供器的结果决定实际发送给模型的消息；返回空消息列表时抛 `InvalidArgumentError`，不会回退使用处理前的原输入。会话历史在持久化写入成功后才更新缓存，写入失败保留原历史。

## 宿主入口

日常宿主构造、资源协议与运行操作只从 `axc_agent_engine.host` 导入；无需实现额外的插件专属宿主接口。此目录的运行时工厂和服务装配属于插件开发层，不是第二套宿主 API。任务接口使用 `host.tasks`，不直接构造领域运行时。

`Host.validate_agent_config(dict)` 返回结构化 AgentConfigIssue，不加载 Agent、不调用工厂、不读引用文件；复用配置 schema、依赖和策略选择规则，资源及 initialize 检查仍在实例化时执行。`Host.is_run_active(run_id)` 只读查询本 Host 从排队到清理完成的运行占用。插话拒绝使用 MessageDeliveryError.code：closed、full、ownership_mismatch、message_id_conflict。插件声明公开 category、清单派生的 required_services、required_resources 与 optional_resources，查询不构造插件。
