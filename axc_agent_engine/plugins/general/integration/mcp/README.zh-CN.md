# mcp

[English](README.md)

## 用途

连接配置的 MCP 服务，将允许的远端工具附加本地策略后提供给 Agent。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, MCPPlugin

registry = PluginRegistry()
registry.register_plugin(MCPPlugin)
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

没有静态工具声明。执行启动时连接已配置的 MCP 服务器，将发现的工具按 `mcp.<server>.<tool>` 注册，并应用允许及拒绝列表。

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

请求超过配置期限即失败，即使会话回调吞掉取消并延迟返回，也不会当作成功。传输失败通过
`MCPTransportError` 保留原始原因，不把供应方自身超时改报为本地期限到期。关闭同时失败时一起报告两个错误，
并保留资源所有权以便显式重试关闭。工具调用仅在显式标记可重试时重试。

插件拥有根据 `servers` 配置打开的 MCP 会话，并在 Agent 卸载时关闭。安装 MCP 依赖或注册插件不会立即连接服务器，连接发生在执行启动阶段。凭据和服务器端点须显式配置；启动或发现失败会终止执行，不发布残缺工具目录。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主管理连接

从 `axc_agent_engine.plugins.general.integration.mcp.host` 导入 `MCPConnection`、`MCPConnectionConfig`、`MCPTool`、`MCPTransportError` 和 `MCPApplicationError`；`MCPPlugin` 仍是主宿主门面的注册类。连接前安装 `axc-agent-engine[mcp]`，导入此模块不会开启会话。

```python
from axc_agent_engine.plugins.general.integration.mcp.host import MCPConnection, MCPConnectionConfig

config = MCPConnectionConfig(name="catalog", transport="http", url="http://127.0.0.1:8000/mcp")
connection = MCPConnection(config)
try:
	await connection.connect()
	tools = await connection.list_tools()
	result = await connection.call_tool("lookup", {"key": "example"})
finally:
	await connection.close()
```

`MCPConnectionConfig` 是有类型的字典，不读取凭据。`stdio` 需要 `command`，可传 `args`、`cwd`、`env`；`http` / `streamable_http` / `sse` 需要 `url`，可传 `headers`。`name` 默认为 `unnamed`，省略传输类型时按是否提供 command 选择 stdio 或 HTTP。`timeout` 默认 60 秒，`connect_timeout` 默认 30 秒；`list_timeout`、`call_timeout` 可覆盖请求期限。连接启动异常原样传播，请求传输失败为 `MCPTransportError`，服务端错误为 `MCPApplicationError`。

`list_tools()` 返回 `list[MCPTool]`；`call_tool(name, arguments, *, retryable=False)` 返回规范化远端内容。列工具允许一次重连，工具调用只有显式选择才重试。`close()` 释放当前连接，后续操作可重新连接。宿主直接创建的连接由宿主负责关闭，与行为插件自己创建的连接相互独立。内部内容转换与生命周期辅助函数不作为宿主接口。

纯文本结果合并文本块；混合结果保留全部图片、资源等内容块，structuredContent 与配套 content 一并返回。配置选项与实际支持的 stdio、http、streamable_http、sse 传输一致。

远端应用拒绝作为明确失败的工具结果返回。配置的重试策略耗尽后的传输故障，以及本地制品持久化失败，直接抛错并终止运行。
