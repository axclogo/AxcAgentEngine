# 应用进程

`runtime_plugin(root, driver, commands, max_processes=1)` 提供 `RUNTIME`。显式选择 `LocalProcessDriver`（POSIX），commands 注入已有 `CommandExecutor`；不自动安装或选择运行时。`start(LaunchSpec)/read/logs/stop/restart/command(CommandRequest)` 支持静态预览、包管理器脚本、原生引擎与构建。`static_launch(directory, port)` 创建仅本机静态服务命令，支持范围读取及 WASM 所需 COOP/COEP；端口由宿主显式指定。默认进程寿命 300 秒、日志 8 MB、单进程；任意用户命令无法统一保证 CPU 上限。作用域关闭取消构建并清理自己的进程树，不关闭宿主执行器。每个活跃宿主使用独占记录目录；崩溃后旧活动记录标记 unknown，禁止按过期 PID 杀进程，由宿主核对。导入工程不会自动执行。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../../../game/game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.

`list_processes` 供代码与 UI 调用方发现记录；游标分页按 ID 排序。

`ProcessRecord.resource_id` 保留宿主驱动资源标识（POSIX 为 PID），仅供核对，不用于重启后盲目杀进程。宿主确认原进程已停止后调用 `resolve_stopped(process_id, evidence)` 留存说明；此操作不提供给 Agent 工具。
