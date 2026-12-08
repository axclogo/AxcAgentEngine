# builtin_tools

[English](README.md)

## 用途

按配置提供文件、命令、HTTP 和制品工具，并执行能力检查。

## 注册与配置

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

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `diff_max_bytes` | `204800` | 文件差异 UTF-8 字节上限。 |
| `load` | `[]` | 要加载的内置工具名列表；为空时加载默认工具集。 |
| `defer` | `[]` | 通过 tool_search 按需激活的工具名列表。 |

## 工具与依赖

声明工具：`tool_search`, `get_time`, `file_read`, `file_list`, `file_grep`, `file_glob`, `file_tree`, `file_info`, `file_write`, `file_append`, `file_edit`, `http_request`, `python_exec`, `shell`, `pip_install`, `artifact_read`, `artifact_search`, `artifact_page`

声明的服务依赖：`SHELL_RISK_CLASSIFIER`，通过清单的 `requires` 由内核校验。命令执行器属于宿主资源，在使用前校验。

通过 `create_host(services=HostServices(command_executor=executor))` 注入执行器；在 YAML 声明命令工具不会自动提供执行器。产物读取使用宿主产物存储，文件操作仍受 Agent 工作区和权限限制。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

命令工具（`shell`、`python_exec`、`pip_install`、`file_grep`）要求宿主显式注入 `CommandExecutor`。资源缺失或格式不合法会在执行前报错，插件不自行创建本地执行器；由宿主选择本地、容器或远程执行。Shell 分类通过执行作用域中声明的 `SHELL_RISK_CLASSIFIER` 服务完成，官方组合显式选择风险提供者。Python 通过公开沙箱适配器使用已注入执行器，也不会替换布尔值为假的自定义执行器。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。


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

文件列表和目录树拒绝指向工作区外的软链接。命令退出码非零或超时时设置 ToolOutput.is_error，并保留日志与产物。HTTP JSON 请求体保留显式 false、0、空字符串和空容器值。

执行器故障、缺失命令依赖及制品持久化失败会向运行流程抛错。已执行命令的非零退出码或超时作为明确失败的工具结果返回。HTTP 请求失败仍返回工具结果；响应制品写入失败直接抛错。
