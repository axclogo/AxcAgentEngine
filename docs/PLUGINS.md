# Plugin directory / 插件目录

[文档导航](README.md) · [插件开发指南](PLUGIN_DEVELOPMENT.md)

Each plugin owns a folder with `manifest.json`, `plugin.py`, `__init__.py` and bilingual documentation. Shared framework contracts live in
`extensions/`, official composition lives in `bundles/`, and pure shared helpers live in `plugin_support/`.
每个插件独占一个目录，必带统一解析的 `manifest.json`、入口和中英文说明；公共扩展契约、装配代码和纯函数辅助代码不混在插件目录中。

The table lists actual plugins, identified by their own manifests. `runtime/`, `general/` and the responsibility categories are namespace folders; nesting depth is unrestricted and does not imply plugin dependencies or automatic loading. Manifest IDs and Agent YAML keys remain independent of these paths.

下表仅列有独立清单的真实插件；分类目录不算插件，不因导入或扫描而自动启用子插件。完整路径见每行文档链接，清单 ID 与分类深度独立。媒体/视频能力位于可选分类，宿主显式装配；不创建空占位目录。

Runtime plugins are mounted through `Kernel.mount` / `create_host(runtime_plugins=...)`.
The official host pre-registers five execution modes; other behavior plugins and custom registries use explicit registration. Select a mode with `runtime.strategy`.
运行时插件通过内核挂载；Agent 行为插件通过注册表注册和 YAML 启用。两类插件的装配入口和作用域不同，
生命周期均由 Kernel 管理，不是把底座能力写进 Agent YAML 即可安装。任务协作插件依赖已挂载的 `task_runtime` 服务。

| Plugin / 插件 | Lifetime / 层次 | Documentation / 说明 |
| --- | --- | --- |
| `media_generation` | Job/batch services + Agent tools / 单作业与批次生成 | [English](../axc_agent_engine/plugins/media/media_generation/README.md) · [中文](../axc_agent_engine/plugins/media/media_generation/README.zh-CN.md) |
| `video_project` | Project + editing services / 项目与编辑事务服务 | [English](../axc_agent_engine/plugins/video/video_project/README.md) · [中文](../axc_agent_engine/plugins/video/video_project/README.zh-CN.md) |
| `video_editing` | Agent editing commands / 人机协作编辑行为 | [English](../axc_agent_engine/plugins/video/video_editing/README.md) · [中文](../axc_agent_engine/plugins/video/video_editing/README.zh-CN.md) |
| `media_processing` | Media processing / 文件处理与渲染 | [English](../axc_agent_engine/plugins/media/media_processing/README.md) · [中文](../axc_agent_engine/plugins/media/media_processing/README.zh-CN.md) |
| `eo` | Execution strategy / 循环策略 | [English](../axc_agent_engine/plugins/general/reasoning/eo/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/eo/README.zh-CN.md) |
| `codeact` | Execution strategy / 循环策略 | [English](../axc_agent_engine/plugins/general/reasoning/codeact/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/codeact/README.zh-CN.md) |
| `ptc` | Execution strategy / 循环策略 | [English](../axc_agent_engine/plugins/general/reasoning/ptc/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/ptc/README.zh-CN.md) |
| `program_runtime` | Runtime service / 内部运行时服务 | [English](../axc_agent_engine/plugins/runtime/program_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/program_runtime/README.zh-CN.md) |
| `agent_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/agent_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/agent_runtime/README.zh-CN.md) |
| `builtin_tools` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/integration/builtin_tools/README.md) · [中文](../axc_agent_engine/plugins/general/integration/builtin_tools/README.zh-CN.md) |
| `collaboration` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/coordination/collaboration/README.md) · [中文](../axc_agent_engine/plugins/general/coordination/collaboration/README.zh-CN.md) |
| `compress` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/context/compress/README.md) · [中文](../axc_agent_engine/plugins/general/context/compress/README.zh-CN.md) |
| `cost_statistics` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/observability/cost_statistics/README.md) · [中文](../axc_agent_engine/plugins/general/observability/cost_statistics/README.zh-CN.md) |
| `graph` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/context/graph/README.md) · [中文](../axc_agent_engine/plugins/general/context/graph/README.zh-CN.md) |
| `hooks` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/integration/hooks/README.md) · [中文](../axc_agent_engine/plugins/general/integration/hooks/README.zh-CN.md) |
| `human_in_the_loop` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/governance/human_in_the_loop/README.md) · [中文](../axc_agent_engine/plugins/general/governance/human_in_the_loop/README.zh-CN.md) |
| `knowledge` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/context/knowledge/README.md) · [中文](../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md) |
| `mcp` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/integration/mcp/README.md) · [中文](../axc_agent_engine/plugins/general/integration/mcp/README.zh-CN.md) |
| `memory` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/context/memory/README.md) · [中文](../axc_agent_engine/plugins/general/context/memory/README.zh-CN.md) |
| `model_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/model_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/model_runtime/README.zh-CN.md) |
| `output_format` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/output/output_format/README.md) · [中文](../axc_agent_engine/plugins/general/output/output_format/README.zh-CN.md) |
| `por` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/reasoning/por/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/por/README.zh-CN.md) |
| `post_process` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/output/post_process/README.md) · [中文](../axc_agent_engine/plugins/general/output/post_process/README.zh-CN.md) |
| `react` | Runtime + Agent behavior / 运行时与 Agent 行为 | [English](../axc_agent_engine/plugins/general/reasoning/react/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/react/README.zh-CN.md) |
| `reflexion` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/reasoning/reflexion/README.md) · [中文](../axc_agent_engine/plugins/general/reasoning/reflexion/README.zh-CN.md) |
| `repetition_guard` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/governance/repetition_guard/README.md) · [中文](../axc_agent_engine/plugins/general/governance/repetition_guard/README.zh-CN.md) |
| `risk_guard` | Runtime + Agent behavior / 运行时与 Agent 行为 | [English](../axc_agent_engine/plugins/general/governance/risk_guard/README.md) · [中文](../axc_agent_engine/plugins/general/governance/risk_guard/README.zh-CN.md) |
| `safety` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/governance/safety/README.md) · [中文](../axc_agent_engine/plugins/general/governance/safety/README.zh-CN.md) |
| `session_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/session_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/session_runtime/README.zh-CN.md) |
| `sessions` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/coordination/sessions/README.md) · [中文](../axc_agent_engine/plugins/general/coordination/sessions/README.zh-CN.md) |
| `skill` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/integration/skill/README.md) · [中文](../axc_agent_engine/plugins/general/integration/skill/README.zh-CN.md) |
| `swarm` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/coordination/swarm/README.md) · [中文](../axc_agent_engine/plugins/general/coordination/swarm/README.zh-CN.md) |
| `task_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/task_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/task_runtime/README.zh-CN.md) |
| `tool_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/tool_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/tool_runtime/README.zh-CN.md) |
| `tracing` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/general/observability/tracing/README.md) · [中文](../axc_agent_engine/plugins/general/observability/tracing/README.zh-CN.md) |
| `workflow_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/runtime/workflow_runtime/README.md) · [中文](../axc_agent_engine/plugins/runtime/workflow_runtime/README.zh-CN.md) |
