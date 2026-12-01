# mcp

[English](README.md)

## 用途

连接配置的 MCP 服务，将允许的远端工具附加本地策略后提供给 Agent。

## 注册与配置

```python
from axc_agent_engine.plugins.mcp.plugin import MCPPlugin

registry.register(MCPPlugin)
```

```yaml
plugins:
  mcp:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `servers` | `[]` | MCP Server 配置列表。 |
| `allowed_tools` | `[]` | 允许暴露的 MCP 工具名列表。 |
| `denied_tools` | `[]` | 禁止暴露的 MCP 工具名列表。 |
| `tool_overrides` | `{}` | 按工具名覆盖 read_only/risk_level/capability/timeout/retryable。 |
| `capability` | `""` | MCP 工具默认 capability。 |
| `risk_level` | `"moderate"` | MCP 工具默认风险等级。 |
| `read_only` | `false` | MCP 工具默认是否只读。 |
| `max_result_bytes` | `512000` | 超过该字节数的 MCP 输出会尝试外部化。 |

## 工具与依赖

声明工具：无；通过钩子或执行策略提供能力。

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
