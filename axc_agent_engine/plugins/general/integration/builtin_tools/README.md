# builtin_tools

[中文](README.zh-CN.md)

## Purpose

Expose selected file, command, HTTP and artifact tools with capability checks.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, BuiltinToolsPlugin

registry = PluginRegistry()
registry.register_plugin(BuiltinToolsPlugin)
```

```yaml
plugins:
  builtin_tools:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `diff_max_bytes` | `204800` | diff_max_bytes |
| `load` | `[]` | Load tools |
| `defer` | `[]` | Deferred tools |

## Tools and dependencies

Declared tools: `tool_search`, `get_time`, `file_read`, `file_list`, `file_grep`, `file_glob`, `file_tree`, `file_info`, `file_write`, `file_append`, `file_edit`, `http_request`, `python_exec`, `shell`, `pip_install`, `artifact_read`, `artifact_search`, `artifact_page`

Declared service dependency: `SHELL_RISK_CLASSIFIER`, declared in the behavior manifest and validated by the kernel. Command executors are host resources checked before use.

Inject the executor with `create_host(services=HostServices(command_executor=executor))`; declaring a command tool in YAML does not supply one. Artifact reads use the host artifact store, and file operations remain constrained by the Agent workspace and permissions.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

Command tools (`shell`, `python_exec`, `pip_install`, `file_grep`) require a host-injected `CommandExecutor`. Missing or malformed resources fail before execution; this plugin never constructs a local executor. The host chooses local, container, or remote execution. Shell classification requires the declared `SHELL_RISK_CLASSIFIER` service in the execution scope; the official bundle explicitly selects the risk provider. Python uses the explicit executor through the public sandbox adapter, including false-valued custom executors.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.


## 宿主需要做什么 / Host responsibilities

使用主门面 `axc_agent_engine.host` 的 `BuiltinToolsPlugin` 注册插件；通过 `HostServices` 注入命令执行器、附件存储，并配置 workspace/权限。参考执行器为同一门面的 `WorkspaceCommandExecutor`，仅约束 cwd，不提供操作系统沙箱。
Register `BuiltinToolsPlugin` from the main host facade; inject command/artifact resources through `HostServices` and configure workspace/permissions. `WorkspaceCommandExecutor` is a cwd-bounded reference, not an OS sandbox.

## 宿主可用的接口 / Host interfaces

无需额外的本插件 host 模块。`PluginRegistry.get_plugin_declaration("builtin_tools")` 是唯一静态发现入口，返回声明；未注册时抛 `NotFoundError`，不构造插件，无 IO。
No additional plugin host module is needed. The registry returns static declarations without constructing plugins or performing IO; an unregistered name raises `NotFoundError`.

```python
from axc_agent_engine.host import BuiltinToolsPlugin, PluginRegistry

registry = PluginRegistry()
registry.register_plugin(BuiltinToolsPlugin)
load = [tool.name for tool in registry.get_plugin_declaration("builtin_tools").tools if tool.loadable]
```

上表是**潜在工具**清单，不能直接作为 load。`loadable=True` 的 17 项才可写入 load/defer；`tool_search.loadable=False`，仅 defer 非空时自动出现，条件见结构化 `availability`。空 load 使用默认工具集；静态声明不代表当前权限允许调用。
The list above contains potential tools, not a load list. Only the 17 entries with `loadable=True` may appear in load/defer. `tool_search` is automatic when defer is non-empty, as defined by its structured `availability`. Empty load selects the defaults; declarations do not grant permissions.

实际注册工具为 load（为空时取默认集）加上 defer 中尚未注册的工具；defer 不必是 load 的子集。延迟项最初不发送模型 schema，tool_search 激活后才提供，调用后再次隐藏。即使全部工具都延迟，tool_search 仍可用于激活。宿主仍须提供对应资源与权限。
Registered tools are the load list (or defaults when empty), plus deferred tools not already registered. Defer need not be a subset of load. Deferred schemas are initially hidden, become visible after tool_search activation, and hide again after invocation. Tool_search remains available when all tools are deferred. Required host resources and permissions still apply.

File listing and tree traversal reject symlinks that escape the workspace. Command nonzero exit codes and timeouts set ToolOutput.is_error while preserving logs and artifacts. HTTP JSON bodies preserve explicit false, zero, empty-string and empty-container values.

Executor failures, missing command dependencies and artifact persistence failures propagate to the run. Only completed commands with a nonzero exit code or timeout become explicit failed tool results. HTTP request failures remain tool results; failure to persist a response artifact propagates.
