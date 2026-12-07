# webfetch

[English](README.md)

## 用途

抓取一个 HTTP/HTTPS 网页，并以文本、Markdown 或原始 HTML 返回。插件只读，和 `builtin_tools.http_request` 共用
SSRF 策略；每次重定向都会在发起下一次请求前重新校验。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, WebFetchPlugin

registry = PluginRegistry()
registry.register_plugin(WebFetchPlugin)
```

```yaml
runtime:
  allowed_capabilities: [webfetch_read]
plugins:
  react:
    enabled: true
  webfetch:
    enabled: true
```

HTML 转换依赖通过 `pip install "axc-agent-engine[webfetch]"` 安装。纯文本抓取不需要该 extra；缺少 HTML 转换依赖
时会明确失败。

## 配置

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `timeout` | `30` | 单次请求总超时秒数，范围 1–120。 |
| `max_bytes` | `5242880` | 响应正文最大字节数。 |
| `max_redirects` | `10` | 手动跟随的最大重定向次数，范围 0–20。 |
| `inline_bytes` | `51200` | 宿主提供 ArtifactStore 时，超过该字节数即外部化正文；内联预览最多 2000 行。 |
| `user_agent` | AxcAgentEngine WebFetch UA | 请求远端的 User-Agent。 |

## 工具

`webfetch` 接受 `url`、可选 `format`（`text`、`markdown`、`html`）和可选 `timeout`。返回最终 URL、内容类型、转换后的
正文、字节数，以及正文外部化时的附件引用。外部化同时需要 ArtifactStore 和已激活的 `artifact_read` 或
`artifact_page` 工具；否则工具明确失败，不把大页面灌入模型上下文。`max_bytes` 限制始终生效。

工具拒绝 URL 内嵌凭据、图片（包括 SVG）、非文本内容、不安全或私网地址、超限响应和重定向循环。空
Content-Type 按文本处理，并接受 JavaScript MIME。转换后输出受 `max_bytes` 限制，HTML 嵌套上限为 10,000 层，
复杂表格降级为纯文本行，属性表规范为单个表头，链接文本按 Markdown 转义。Cloudflare `403` 挑战会使用非浏览器
User-Agent 重试一次。

## 清单与注册

包身份、入口和接口声明见 [manifest.json](manifest.json)。宿主显式注册 `WebFetchPlugin`；在 YAML 中启用插件不会安装
依赖，也不会创建宿主资源。

## 资源归属与失败

插件不在调用之间持有 HTTP 客户端或外部资源；每次调用创建并关闭自己的 `httpx` 客户端。可选 ArtifactStore 由宿主
拥有。URL 策略、传输、超时和内容失败转换为失败工具结果；附件持久化失败和缺少可选 HTML 依赖直接传播。

## 验证

运行 `python -m pytest tests/plugins/test_webfetch_plugin.py tests/acceptance/test_webfetch.py -q`。
