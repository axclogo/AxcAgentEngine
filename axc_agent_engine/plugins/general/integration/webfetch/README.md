# webfetch

[中文](README.zh-CN.md)

## Purpose

Fetch one HTTP or HTTPS page as text, Markdown, or raw HTML. The plugin is read-only and uses the same SSRF policy as
`builtin_tools.http_request`; every redirect is validated before the next request.

## Registration and configuration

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

Install HTML conversion dependencies with `pip install "axc-agent-engine[webfetch]"`. Plain-text fetching works without
the extra; HTML-to-Markdown and visible-text extraction fail explicitly when it is missing.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `timeout` | `30` | Total request timeout in seconds, 1–120. |
| `max_bytes` | `5242880` | Maximum response body size in bytes. |
| `max_redirects` | `10` | Maximum manually followed redirects, 0–20. |
| `inline_bytes` | `51200` | Externalize content above this size when an artifact store is present; inline previews are also capped at 2000 lines. |
| `user_agent` | AxcAgentEngine WebFetch UA | User-Agent sent to the remote server. |

## Tool

`webfetch` accepts `url`, optional `format` (`text`, `markdown`, or `html`), and optional `timeout`. It returns the final
URL, content type, converted content, byte size, and an artifact reference when the body was externalized. Externalization
requires both an artifact store and an active `artifact_read` or `artifact_page` tool; otherwise the tool fails
explicitly instead of loading a large page into model context. The configured `max_bytes` limit always applies.

The tool rejects embedded URL credentials, images (including SVG), non-textual content, unsafe/private destinations,
oversized responses, and redirect loops. Empty content-type is treated as text; JavaScript MIME types are accepted.
Converted output is capped at `max_bytes`, HTML nesting is limited to 10,000 levels, complex tables fall back to plain
rows, property tables are normalized to one header row, and link labels are escaped for Markdown. A Cloudflare `403`
challenge is retried once with a non-browser User-Agent.

## Manifest and registration

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). The host explicitly
registers `WebFetchPlugin`; enabling the plugin in YAML does not install dependencies or create host resources.

## Ownership and failures

The plugin owns no HTTP client or external resource across calls. Each invocation creates and closes its `httpx` client.
The host owns the optional artifact store. URL policy, transport, timeout, and content failures become failed tool
results; artifact persistence failures and missing optional HTML dependencies propagate.

## Validation

Run `python -m pytest tests/plugins/test_webfetch_plugin.py tests/acceptance/test_webfetch.py -q`.
