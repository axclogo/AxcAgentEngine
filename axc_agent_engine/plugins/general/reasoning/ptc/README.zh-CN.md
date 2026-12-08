# Programmatic Tool Calling

[manifest.json](manifest.json) · [plugin.py](plugin.py)

通过 `run_code` 在 Python 中组织注册工具调用，支持循环、条件、批次和结果筛选。侧重批量查询、多工具流程和视频镜头质检汇总；与 CodeAct 的直接计算不同，普通工具仅通过程序 SDK 调用，任务提交等结束运行的工具保留直接调用入口。

清单要求 `runtime.program_loop_factory`，由官方默认组合的 `program_runtime` 提供。用户无需选择或启用内部执行插件。配置 `program_timeout=60` 秒、`max_output_bytes=65536`、`max_tool_calls=100`，均须为正整数；工具调用上限是每次程序执行的子调用数，运行总轮次仍受 runtime 限制。

宿主必须通过 `mounts={"program.executor": executor}` 注入 `ProgramExecutor`，从主门面导入协议和 DTO；YAML 不携带资源实例。执行工具要求 `python_exec` 能力授权。缺资源、错误资源类型和基础设施错误直接失败，不回退到其他执行器。宿主拥有执行器，插件不关闭它。

`LocalPythonProgramExecutor` 是可显式选择的本地进程适配器，不隔离文件系统、网络或凭据；生产宿主应提供符合其授权边界的隔离执行器。每次程序有独立 Python 进程，不保留跨轮 Python 变量。需要跨轮保留的结果写入宿主工作区或使用工具产物，检查点不序列化解释器。

生成代码的非零退出码作为明确的工具失败反馈返回模型；配置、桥接和供应方异常直接传播。程序与子工具没有隐式重放。取消/超时等待子调用清理并终止本地进程组；不能撤销已经确认的外部写入。检查点恢复仅从完成轮次继续，未确认写入按现有流程拒绝恢复。

SDK 使用同步 `tools.call(name, **arguments)` 和 `tools.batch([{"name": name, "arguments": args}, ...])`。每项返回 `success/content/error/artifacts`；程序应检查 success。批次保留请求顺序，连续只读工具受运行并发上限约束，写工具按序执行。SDK 名单是该轮已注册的非延迟、非终止工具，不包含 run_code；权限仍逐次检查，不是 SDK 出现即授权。子工具经过参数校验、权限、审批、钩子、审计与写入结算；必需回执自动保留，不能通过省略 print 隐去。普通中间结果不进入模型上下文，只有打印输出和必要回执进入。延迟工具在本模式不进入 SDK，使用需要的工具时显式加载。

```yaml
name: example
runtime:
  strategy: ptc
```

代码模式还需宿主注入执行器并授予能力，完整装配见 [SDK](../../../../../docs/SDK.md#五种循环模式)。

[Acceptance tests / 验收测试](../../../../../tests/acceptance/test_execution_modes.py)

任务必须由 WorkspaceHandle.program_executor 提供专属执行器；GitWorktreeProvider 可配置 program_executor_factory。不会用 Agent 全局 mount 绕过任务工作区隔离要求。

PTC 不接受延迟原生工具配置：存在 deferred 工具时在模型调用前直接报错。请把需要的工具显式 load，避免工具搜索钩子向 PTC 添加额外原生调用入口。`run_code` 是本模式保留名称，与宿主注册工具冲突时直接报错。

通过 PluginRegistry.get_plugin_declaration 静态查询可得到 category="strategy"、required_resources=("program.executor",) 和来自清单的 required_services；查询不构造执行器。
