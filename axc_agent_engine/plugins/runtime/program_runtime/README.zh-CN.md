# Program runtime

CodeAct/PTC 的共享实现服务，不是第六种用户循环选项。[manifest.json](manifest.json) 的 runtime 入口要求 `runtime.tool_executor`，提供 `runtime.program_loop_factory`，契约在 `extensions.programs`。官方默认组合显式挂载，自定义内核必须提供对应服务。

每个运行持有工具覆盖注册表与程序状态，循环关闭时释放。ProgramExecutor 由宿主持有，服务不创建或关闭宿主执行器。程序与子调用沿用工具权限、钩子、审计及副作用记录；编排调用不占叶子工具槽，子工具共享原运行信号量。程序串行执行，不自动重试，不能递归调用自身或通过 SDK 调用结束任务的工具。

模型请求的整批调用交给现有工具执行器，统一处理原生只读工具并发、写入串行和终止工具。整批调用及轮末钩子完成、轮次检查点保存后，再交付工具结果事件。在结果事件处暂停，恢复时已有完整调用结果，不遗漏或重放同轮其他调用；执行过程中取消仍遵守未确认副作用的恢复规则。

没有独立 YAML 配置，模式配置及资源归属见 [CodeAct](../../general/reasoning/codeact/README.zh-CN.md) 和 [PTC](../../general/reasoning/ptc/README.zh-CN.md)。配置、依赖、桥接及清理错误直接传播。验收入口：[公开五模式流程](../../../../tests/acceptance/test_execution_modes.py)。
