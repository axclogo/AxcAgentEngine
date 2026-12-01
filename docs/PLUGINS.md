# Plugin directory / 插件目录

[文档导航](README.md) · [插件开发指南](PLUGIN_DEVELOPMENT.md)

Each plugin owns a folder with `manifest.json`, `plugin.py`, `__init__.py` and bilingual documentation. Shared framework contracts live in
`extensions/`, official composition lives in `bundles/`, and pure shared helpers live in `plugin_support/`.
每个插件独占一个目录，必带统一解析的 `manifest.json`、入口和中英文说明；公共扩展契约、装配代码和纯函数辅助代码不混在插件目录中。

Runtime plugins are mounted through `Kernel.mount` / `create_agent_host(runtime_plugins=...)`.
Agent behavior plugins are explicitly registered in `PluginRegistry` and enabled in Agent YAML.
运行时插件通过内核挂载；Agent 行为插件通过注册表注册和 YAML 启用。两类插件的生命周期不同，
不是把底座能力写进 Agent YAML 即可安装。任务协作插件依赖已挂载的 `task_runtime` 服务。

| Plugin / 插件 | Lifetime / 层次 | Documentation / 说明 |
| --- | --- | --- |
| `agent_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/agent_runtime/README.md) · [中文](../axc_agent_engine/plugins/agent_runtime/README.zh-CN.md) |
| `builtin_tools` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/builtin_tools/README.md) · [中文](../axc_agent_engine/plugins/builtin_tools/README.zh-CN.md) |
| `collaboration` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/collaboration/README.md) · [中文](../axc_agent_engine/plugins/collaboration/README.zh-CN.md) |
| `compress` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/compress/README.md) · [中文](../axc_agent_engine/plugins/compress/README.zh-CN.md) |
| `cost_statistics` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/cost_statistics/README.md) · [中文](../axc_agent_engine/plugins/cost_statistics/README.zh-CN.md) |
| `graph` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/graph/README.md) · [中文](../axc_agent_engine/plugins/graph/README.zh-CN.md) |
| `hooks` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/hooks/README.md) · [中文](../axc_agent_engine/plugins/hooks/README.zh-CN.md) |
| `human_in_the_loop` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/human_in_the_loop/README.md) · [中文](../axc_agent_engine/plugins/human_in_the_loop/README.zh-CN.md) |
| `knowledge` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/knowledge/README.md) · [中文](../axc_agent_engine/plugins/knowledge/README.zh-CN.md) |
| `mcp` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/mcp/README.md) · [中文](../axc_agent_engine/plugins/mcp/README.zh-CN.md) |
| `memory` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/memory/README.md) · [中文](../axc_agent_engine/plugins/memory/README.zh-CN.md) |
| `model_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/model_runtime/README.md) · [中文](../axc_agent_engine/plugins/model_runtime/README.zh-CN.md) |
| `output_format` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/output_format/README.md) · [中文](../axc_agent_engine/plugins/output_format/README.zh-CN.md) |
| `por` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/por/README.md) · [中文](../axc_agent_engine/plugins/por/README.zh-CN.md) |
| `post_process` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/post_process/README.md) · [中文](../axc_agent_engine/plugins/post_process/README.zh-CN.md) |
| `react` | Runtime + Agent behavior / 运行时与 Agent 行为 | [English](../axc_agent_engine/plugins/react/README.md) · [中文](../axc_agent_engine/plugins/react/README.zh-CN.md) |
| `reflexion` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/reflexion/README.md) · [中文](../axc_agent_engine/plugins/reflexion/README.zh-CN.md) |
| `repetition_guard` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/repetition_guard/README.md) · [中文](../axc_agent_engine/plugins/repetition_guard/README.zh-CN.md) |
| `risk_guard` | Runtime + Agent behavior / 运行时与 Agent 行为 | [English](../axc_agent_engine/plugins/risk_guard/README.md) · [中文](../axc_agent_engine/plugins/risk_guard/README.zh-CN.md) |
| `safety` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/safety/README.md) · [中文](../axc_agent_engine/plugins/safety/README.zh-CN.md) |
| `session_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/session_runtime/README.md) · [中文](../axc_agent_engine/plugins/session_runtime/README.zh-CN.md) |
| `sessions` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/sessions/README.md) · [中文](../axc_agent_engine/plugins/sessions/README.zh-CN.md) |
| `skill` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/skill/README.md) · [中文](../axc_agent_engine/plugins/skill/README.zh-CN.md) |
| `swarm` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/swarm/README.md) · [中文](../axc_agent_engine/plugins/swarm/README.zh-CN.md) |
| `task_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/task_runtime/README.md) · [中文](../axc_agent_engine/plugins/task_runtime/README.zh-CN.md) |
| `tool_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/tool_runtime/README.md) · [中文](../axc_agent_engine/plugins/tool_runtime/README.zh-CN.md) |
| `tracing` | Agent behavior / Agent 行为 | [English](../axc_agent_engine/plugins/tracing/README.md) · [中文](../axc_agent_engine/plugins/tracing/README.zh-CN.md) |
| `workflow_runtime` | Runtime service / 运行时服务 | [English](../axc_agent_engine/plugins/workflow_runtime/README.md) · [中文](../axc_agent_engine/plugins/workflow_runtime/README.zh-CN.md) |
