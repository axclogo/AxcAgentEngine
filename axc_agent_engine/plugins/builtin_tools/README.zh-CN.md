# builtin_tools

[English](README.md)

## 用途

按配置提供文件、命令、HTTP 和制品工具，并执行能力检查。

## 注册与配置

```python
from axc_agent_engine.plugins.builtin_tools.plugin import BuiltinToolsPlugin

registry.register(BuiltinToolsPlugin)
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

声明的服务依赖：`SHELL_RISK_CLASSIFIER`，通过 `required_services` 由内核校验。命令执行器属于宿主资源，在使用前校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

命令工具（`shell`、`python_exec`、`pip_install`、`file_grep`）要求宿主显式注入 `CommandExecutor`。资源缺失或格式不合法会在执行前报错，插件不自行创建本地执行器；由宿主选择本地、容器或远程执行。Shell 分类通过执行作用域中声明的 `SHELL_RISK_CLASSIFIER` 服务完成，官方组合显式选择风险提供者。Python 通过公开沙箱适配器使用已注入执行器，也不会替换布尔值为假的自定义执行器。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
