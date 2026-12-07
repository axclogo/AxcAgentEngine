"""Tests for the webfetch content pipeline and tool contract. webfetch 内容管道与工具契约测试。"""

import asyncio

import httpx
import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.host import PluginRegistry, WebFetchPlugin
from axc_agent_engine.plugin_support import http_policy
from axc_agent_engine.plugins.general.integration.webfetch import client as webfetch_client
from axc_agent_engine.plugins.general.integration.webfetch import plugin as webfetch_plugin
from axc_agent_engine.plugins.general.integration.webfetch.client import WebFetchClient, WebFetchError, WebFetchOptions
from axc_agent_engine.plugins.general.integration.webfetch.html import html_to_markdown, html_to_text
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
	monkeypatch.setattr(http_policy, "resolve_host_ips", lambda host: ["93.184.216.34"])


def test_html_conversion_preserves_structure_and_removes_hidden_content():
	html = """
	<html><head><script>bad()</script></head><body>
	<h1>Title</h1><p>Hello <strong>world</strong>.</p>
	<div hidden>secret</div><div aria-hidden="true">also secret</div>
	<ul><li>One</li><li>Two</li></ul>
	<pre><code class="language-python">print(1)</code></pre>
	</body></html>
	"""
	markdown = html_to_markdown(html)
	assert "# Title" in markdown and "**world**" in markdown
	assert "- One" in markdown and "```python\nprint(1)\n```" in markdown
	assert "secret" not in markdown and "bad()" not in markdown
	assert html_to_text(html) == "Title Hello world. One Two print(1)"


def test_definition_terms_and_link_labels_are_markdown_safe():
	assert html_to_markdown("<dl><dt>Term</dt><dd>Description</dd></dl>") == "**Term**\n:   Description"
	markdown = html_to_markdown('<p><a href="/caption">&lt;caption&gt;</a></p>')
	assert markdown == "[\\<caption\\>](/caption)"


def test_property_table_does_not_gain_an_empty_header():
	html = '<table><tbody><tr><th scope="row"><a href="/a">A</a></th><td><a href="/b">B</a></td></tr></tbody></table>'
	assert html_to_markdown(html) == "| [A](/a) | [B](/b) |\n| --- | --- |"


def test_complex_table_falls_back_to_plain_rows():
	html = '<table><caption>Cap</caption><tr><td rowspan="2">A</td><td>B</td></tr><tr><td>C</td></tr></table>'
	assert html_to_markdown(html) == "Cap\nA | B\nC"


def test_html_nesting_limit_is_enforced():
	html = "<div>" * 10_001 + "deep" + "</div>" * 10_001
	with pytest.raises(ValueError, match="HTML nesting exceeds"):
		html_to_markdown(html)


async def test_fetch_plain_text_sends_format_headers():
	def handler(request):
		assert request.headers["accept"] == (
			"text/markdown;q=1.0, text/x-markdown;q=0.9, text/plain;q=0.8, text/html;q=0.7, */*;q=0.1"
		)
		assert "AxcAgentEngine-User" in request.headers["user-agent"]
		return httpx.Response(200, text="hello", headers={"content-type": "text/plain; charset=utf-8"})

	result = await WebFetchClient(transport=httpx.MockTransport(handler)).fetch(
		"https://example.test/docs#fragment", WebFetchOptions()
	)
	assert result.url == "https://example.test/docs"
	assert result.output == "hello"


async def test_fetch_converts_html_to_markdown():
	html = "<h1>Title</h1><p>Hello <em>world</em>.</p>"
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text=html, headers={"content-type": "text/html"})
		)
	)
	result = await client.fetch("https://example.test", WebFetchOptions(format="markdown"))
	assert result.output == "# Title\n\nHello *world*."


async def test_converted_output_is_capped_without_splitting_utf8(monkeypatch):
	monkeypatch.setattr(webfetch_client, "html_to_markdown", lambda content: "😀😀😀")
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="x", headers={"content-type": "text/html"})
		)
	)
	result = await client.fetch("https://example.test", WebFetchOptions(max_bytes=6))
	assert result.output == "😀"
	assert result.truncated is True


async def test_fetch_supports_text_and_raw_html_formats():
	html = "<h1>Title</h1><p>Hello <strong>world</strong>.</p>"
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text=html, headers={"content-type": "text/html"})
		)
	)
	assert (await client.fetch("https://example.test", WebFetchOptions(format="text"))).output == "Title Hello world."
	assert (await client.fetch("https://example.test", WebFetchOptions(format="html"))).output == html


async def test_redirect_is_followed_and_revalidated():
	seen = []

	def handler(request):
		seen.append(str(request.url))
		if request.url.path == "/start":
			return httpx.Response(302, headers={"location": "/final", "content-type": "text/plain"})
		return httpx.Response(200, text="done", headers={"content-type": "text/plain"})

	client = WebFetchClient(transport=httpx.MockTransport(handler))
	result = await client.fetch("https://example.test/start", WebFetchOptions())
	assert result.output == "done"
	assert seen == ["https://example.test/start", "https://example.test/final"]


@pytest.mark.parametrize(
	"response,maximum,match",
	[
		(httpx.Response(302, headers={"content-type": "text/plain"}), 1, "missing Location"),
		(httpx.Response(302, headers={"location": "/again", "content-type": "text/plain"}), 0, "Too many redirects"),
	],
)
async def test_invalid_redirect_is_rejected(response, maximum, match):
	client = WebFetchClient(transport=httpx.MockTransport(lambda request: response))
	with pytest.raises(WebFetchError, match=match):
		await client.fetch("https://example.test/start", WebFetchOptions(max_redirects=maximum))


async def test_redirect_to_private_address_is_blocked_before_request():
	calls = []

	def handler(request):
		calls.append(str(request.url))
		return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

	client = WebFetchClient(transport=httpx.MockTransport(handler))
	with pytest.raises(WebFetchError, match="Blocked unsafe IP"):
		await client.fetch("https://example.test/start", WebFetchOptions())
	assert calls == ["https://example.test/start"]


async def test_response_byte_limit_is_enforced():
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="abcdef", headers={"content-type": "text/plain"})
		)
	)
	with pytest.raises(WebFetchError, match="Response too large"):
		await client.fetch("https://example.test", WebFetchOptions(max_bytes=3))


async def test_http_status_error_is_reported():
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(404, text="missing", headers={"content-type": "text/plain"})
		)
	)
	with pytest.raises(WebFetchError, match="HTTP 404"):
		await client.fetch("https://example.test", WebFetchOptions())


@pytest.mark.parametrize("value", ["not-a-number", "-1"])
async def test_invalid_content_length_is_rejected(value):
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(
				200, text="ok", headers={"content-type": "text/plain", "content-length": value}
			)
		)
	)
	with pytest.raises(WebFetchError, match="Invalid Content-Length"):
		await client.fetch("https://example.test", WebFetchOptions())


async def test_non_textual_content_is_rejected():
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, content=b"png", headers={"content-type": "image/png"})
		)
	)
	with pytest.raises(WebFetchError, match="Unsupported fetched image content type"):
		await client.fetch("https://example.test", WebFetchOptions())


@pytest.mark.parametrize("content_type", ["", "application/javascript", "application/x-javascript"])
async def test_additional_textual_mime_types_are_accepted(content_type):
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="ok", headers={"content-type": content_type})
		)
	)
	assert (await client.fetch("https://example.test", WebFetchOptions())).output == "ok"


async def test_svg_is_rejected_like_opencode():
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="<svg/>", headers={"content-type": "image/svg+xml"})
		)
	)
	with pytest.raises(WebFetchError, match="Unsupported fetched image content type"):
		await client.fetch("https://example.test", WebFetchOptions())


async def test_cloudflare_challenge_retries_once():
	agents = []

	def handler(request):
		agents.append(request.headers["user-agent"])
		if len(agents) == 1:
			return httpx.Response(403, headers={"cf-mitigated": "challenge"})
		return httpx.Response(200, text="ok", headers={"content-type": "text/plain"})

	client = WebFetchClient(transport=httpx.MockTransport(handler))
	result = await client.fetch("https://example.test", WebFetchOptions())
	assert result.output == "ok"
	assert agents == [WebFetchOptions().user_agent, "AxcAgentEngine-WebFetch"]


async def test_cloudflare_retry_still_fails_when_challenge_remains():
	client = WebFetchClient(
		transport=httpx.MockTransport(lambda request: httpx.Response(403, headers={"cf-mitigated": "challenge"}))
	)
	with pytest.raises(WebFetchError, match="was not resolved"):
		await client.fetch("https://example.test", WebFetchOptions())


async def test_false_valued_policy_is_not_replaced():
	class FalsePolicy(http_policy.HttpUrlPolicy):
		def __bool__(self):
			return False

	client = WebFetchClient(
		policy=FalsePolicy(),
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="ok", headers={"content-type": "text/plain"})
		),
	)
	assert (await client.fetch("https://example.test", WebFetchOptions())).output == "ok"


async def test_embedded_credentials_are_rejected():
	client = WebFetchClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
	with pytest.raises(WebFetchError, match="credentials"):
		await client.fetch("https://user:pass@example.test", WebFetchOptions())


async def test_malformed_url_is_a_fetch_error():
	client = WebFetchClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
	with pytest.raises(WebFetchError, match="Invalid URL"):
		await client.fetch("http://[invalid", WebFetchOptions())


async def test_plugin_externalizes_large_content(monkeypatch):
	store = InMemoryArtifactStore()
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	ctx.tool_registry.register(
		ToolDefinition(name="artifact_read", display_name="读取附件", description="Read artifact")
	)
	plugin = WebFetchPlugin()
	plugin.initialize({"inline_bytes": 8}, ctx)
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="0123456789", headers={"content-type": "text/plain"})
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	result = await plugin.get_tools()[0].execute({"url": "https://example.test"}, {"artifact_store": store})
	assert result.content["externalized"] is True
	assert result.content["truncated"] is False
	assert result.content["output"] == "01234567"
	assert result.artifacts[0].id == result.content["artifact_id"]
	assert (await store.read_artifact(result.content["artifact_id"])).content == "0123456789"
	assert "artifact_read/artifact_page" in result.context_view()


async def test_artifact_write_failure_propagates(monkeypatch):
	class FailingStore:
		async def write_text(self, *args, **kwargs):
			raise OSError("disk full")

	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	ctx.tool_registry.register(
		ToolDefinition(name="artifact_read", display_name="读取附件", description="Read artifact")
	)
	plugin = WebFetchPlugin()
	plugin.initialize({"inline_bytes": 8}, ctx)
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="0123456789", headers={"content-type": "text/plain"})
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	with pytest.raises(OSError, match="disk full"):
		await plugin.get_tools()[0].execute({"url": "https://example.test"}, {"artifact_store": FailingStore()})


@pytest.mark.parametrize("with_store", [False, True])
async def test_large_content_without_artifact_reader_fails(monkeypatch, with_store):
	store = InMemoryArtifactStore() if with_store else None
	plugin = WebFetchPlugin()
	plugin.initialize({"inline_bytes": 8}, PluginContext())
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="0123456789", headers={"content-type": "text/plain"})
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	context = {"artifact_store": store} if store is not None else {}
	result = await plugin.get_tools()[0].execute({"url": "https://example.test"}, context)
	assert result.is_error and "inline limit" in result.content
	assert result.artifacts == []


async def test_deferred_artifact_reader_does_not_allow_externalization(monkeypatch):
	store = InMemoryArtifactStore()
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	ctx.tool_registry.register(
		ToolDefinition(name="artifact_read", display_name="读取附件", description="Read artifact", deferred=True)
	)
	plugin = WebFetchPlugin()
	plugin.initialize({"inline_bytes": 8}, ctx)
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="0123456789", headers={"content-type": "text/plain"})
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	result = await plugin.get_tools()[0].execute({"url": "https://example.test"}, {"artifact_store": store})
	assert result.is_error and "inline limit" in result.content


async def test_plugin_returns_explicit_fetch_error(monkeypatch):
	plugin = WebFetchPlugin()
	plugin.initialize({"max_bytes": 3}, PluginContext())
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(200, text="abcdef", headers={"content-type": "text/plain"})
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	result = await plugin.get_tools()[0].execute({"url": "https://example.test"}, {})
	assert result.is_error and "Response too large" in result.content


@pytest.mark.parametrize(
	"config,match",
	[
		({"timeout": 0}, "timeout"),
		({"max_bytes": 0}, "max_bytes"),
		({"max_redirects": -1}, "max_redirects"),
		({"inline_bytes": 0}, "inline_bytes"),
		({"user_agent": ""}, "user_agent"),
	],
)
def test_invalid_configuration_fails_during_initialization(config, match):
	with pytest.raises(ValueError, match=match):
		WebFetchPlugin().initialize(config, PluginContext())


def test_plugin_declaration_is_registered():
	registry = PluginRegistry()
	registry.register_plugin(WebFetchPlugin)
	declaration = registry.get_plugin_declaration("webfetch")
	assert declaration.tools[0].name == "webfetch"
	assert declaration.capabilities[0].name == "webfetch_read"


async def test_timeout_is_reported_as_fetch_error():
	async def slow(request):
		await asyncio.sleep(0.05)
		return httpx.Response(200, text="late", headers={"content-type": "text/plain"})

	client = WebFetchClient(transport=httpx.MockTransport(slow))
	with pytest.raises(WebFetchError, match="Request timed out"):
		await client.fetch("https://example.test", WebFetchOptions(timeout=0.001))
