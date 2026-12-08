# CodeAct

[manifest.json](manifest.json) · [plugin.py](plugin.py)

通过 `execute_code` 编写并执行 Python，观察标准输出和错误后修正代码，也可以直接调用已注册工具。侧重直接计算、数据分析、文件处理和编程；与 PTC 的程序内工具编排不同，CodeAct 程序不开放工具 RPC。

清单要求 `runtime.program_loop_factory`，由官方默认组合的 `program_runtime` 提供。用户无需选择或启用内部执行插件。配置 `program_timeout=60` 秒、`max_output_bytes=65536`，均须为正整数；运行总轮次仍受 runtime 限制。

宿主必须通过 `mounts={"program.executor": executor}` 注入 `ProgramExecutor`，从主门面导入协议和 DTO；YAML 不携带资源实例。执行工具要求 `python_exec` 能力授权。缺资源、错误资源类型和基础设施错误直接失败，不回退到其他执行器。宿主拥有执行器，插件不关闭它。

`LocalPythonProgramExecutor` 是可显式选择的本地进程适配器，不隔离文件系统、网络或凭据；生产宿主应提供符合其授权边界的隔离执行器。每次程序有独立 Python 进程，不保留跨轮 Python 变量。需要跨轮保留的结果写入宿主工作区或使用工具产物，检查点不序列化解释器。

生成代码的非零退出码作为明确的工具失败反馈返回模型；配置、桥接和供应方异常直接传播。程序与子工具没有隐式重放。取消/超时等待子调用清理并终止本地进程组；不能撤销已经确认的外部写入。检查点恢复仅从完成轮次继续，未确认写入按现有流程拒绝恢复。

```yaml
name: example
runtime:
  strategy: codeact
```

代码模式还需宿主注入执行器并授予能力，完整装配见 [SDK](../../../../../docs/SDK.md#五种循环模式)。

[Acceptance tests / 验收测试](../../../../../tests/acceptance/test_execution_modes.py)

任务必须由 WorkspaceHandle.program_executor 提供专属执行器；GitWorktreeProvider 可配置 program_executor_factory。不会用 Agent 全局 mount 绕过任务工作区隔离要求。

通过 PluginRegistry.get_plugin_declaration 静态查询可得到 category="strategy"、required_resources=("program.executor",) 和来自清单的 required_services；查询不构造执行器。
