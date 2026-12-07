"""HTTP client and content pipeline for webfetch. webfetch 的 HTTP 客户端与内容处理管道。"""

import asyncio
from dataclasses import dataclass, replace
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from axc_agent_engine.plugin_support.http_policy import HttpUrlPolicy
from axc_agent_engine.plugins.general.integration.webfetch.html import html_to_markdown, html_to_text

DEFAULT_USER_AGENT = (
	"Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; "
	"AxcAgentEngine-User/1.0; +https://github.com/axclogo/AxcAgentEngine"
)
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class WebFetchError(RuntimeError):
	"""An expected URL, transport, policy, or content failure. URL、传输、策略或内容失败。"""


@dataclass(frozen=True)
class WebFetchOptions:
	format: str = "markdown"
	timeout: int = 30
	max_bytes: int = 5 * 1024 * 1024
	max_redirects: int = 10
	user_agent: str = DEFAULT_USER_AGENT


@dataclass(frozen=True)
class WebFetchResult:
	url: str
	content_type: str
	output: str
	truncated: bool = False


class WebFetchClient:
	def __init__(self, policy: HttpUrlPolicy | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
		self._policy = HttpUrlPolicy() if policy is None else policy
		self._transport = transport

	async def fetch(self, url: str, options: WebFetchOptions) -> WebFetchResult:
		"""Fetch one URL with bounded redirects and body size. 在重定向与响应大小限制内抓取一个 URL。"""
		try:
			async with asyncio.timeout(options.timeout):
				current = _validate_url(url)
				async with httpx.AsyncClient(
					timeout=options.timeout, follow_redirects=False, transport=self._transport
				) as client:
					for redirect in range(options.max_redirects + 1):
						if error := await self._policy.validate_url(current):
							raise WebFetchError(error)
						async with client.stream("GET", current, headers=_headers(options)) as response:
							if response.status_code in REDIRECT_STATUSES:
								current = _next_url(current, response, options.max_redirects, redirect)
								continue
							if _is_cloudflare_challenge(response):
								return await self._retry_cloudflare(client, current, options)
							return await self._read_response(response, current, options)
				raise WebFetchError(f"Too many redirects (more than {options.max_redirects})")
		except TimeoutError as exc:
			raise WebFetchError(f"Request timed out after {options.timeout} seconds") from exc
		except (httpx.HTTPError, httpx.InvalidURL) as exc:
			raise WebFetchError(str(exc)) from exc

	async def _retry_cloudflare(self, client: httpx.AsyncClient, url: str, options: WebFetchOptions) -> WebFetchResult:
		"""Retry a Cloudflare challenge once with a non-browser user agent. 使用非浏览器 UA 重试一次 Cloudflare 挑战。"""
		retry = replace(options, user_agent="AxcAgentEngine-WebFetch")
		async with client.stream("GET", url, headers=_headers(retry)) as response:
			if _is_cloudflare_challenge(response):
				raise WebFetchError("Cloudflare challenge was not resolved")
			return await self._read_response(response, url, retry)

	async def _read_response(self, response: httpx.Response, url: str, options: WebFetchOptions) -> WebFetchResult:
		"""Validate and read one final response. 校验并读取最终响应。"""
		try:
			response.raise_for_status()
		except httpx.HTTPStatusError as exc:
			raise WebFetchError(f"HTTP {response.status_code} for {url}") from exc
		content_type = response.headers.get("content-type", "")
		mime = content_type.split(";", 1)[0].strip().lower()
		if mime.startswith("image/"):
			raise WebFetchError(f"Unsupported fetched image content type: {mime}")
		if not _is_textual(content_type):
			raise WebFetchError(f"Unsupported fetched file content type: {mime or 'unknown'}")
		_declared_size(response, options.max_bytes)
		body = await _read_body(response, options.max_bytes)
		content = body.decode("utf-8", errors="replace")
		try:
			output = _convert(content, content_type, options.format)
		except ValueError as exc:
			raise WebFetchError(str(exc)) from exc
		output, truncated = _bounded_output(output, options.max_bytes)
		return WebFetchResult(url, content_type, output, truncated)


def _validate_url(url: str) -> str:
	"""Allow only credential-free HTTP URLs and remove fragments. 仅允许无凭据 HTTP URL 并移除 fragment。"""
	try:
		parts = urlsplit(url)
		hostname = parts.hostname
	except ValueError as exc:
		raise WebFetchError(f"Invalid URL: {exc}") from exc
	if parts.scheme not in {"http", "https"}:
		raise WebFetchError("URL must use http:// or https://")
	if not hostname:
		raise WebFetchError("URL hostname is required")
	if parts.username or parts.password:
		raise WebFetchError("URL must not include credentials")
	return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _next_url(current: str, response: httpx.Response, maximum: int, redirect: int) -> str:
	"""Resolve and validate the next redirect target. 解析并校验下一个重定向目标。"""
	if redirect >= maximum:
		raise WebFetchError(f"Too many redirects (more than {maximum})")
	location = response.headers.get("location")
	if not location:
		raise WebFetchError("Redirect response is missing Location")
	return _validate_url(urljoin(current, location))


def _headers(options: WebFetchOptions) -> dict[str, str]:
	"""Build format-aware request headers. 构造按输出格式选择的请求头。"""
	accept = {
		"markdown": "text/markdown;q=1.0, text/x-markdown;q=0.9, text/plain;q=0.8, text/html;q=0.7, */*;q=0.1",
		"text": "text/plain;q=1.0, text/markdown;q=0.9, text/html;q=0.8, */*;q=0.1",
		"html": "text/html;q=1.0, application/xhtml+xml;q=0.9, text/plain;q=0.8, text/markdown;q=0.7, */*;q=0.1",
	}[options.format]
	return {"User-Agent": options.user_agent, "Accept": accept, "Accept-Language": "en-US,en;q=0.9"}


def _is_cloudflare_challenge(response: httpx.Response) -> bool:
	"""Identify a Cloudflare challenge response. 识别 Cloudflare 挑战响应。"""
	return response.status_code == 403 and response.headers.get("cf-mitigated") == "challenge"


def _is_textual(content_type: str) -> bool:
	"""Accept textual MIME types using the same categories as OpenCode. 按 OpenCode 相同类别接受文本 MIME。"""
	mime = content_type.split(";", 1)[0].strip().lower()
	if not mime or mime.startswith("text/"):
		return True
	if mime in {"application/json", "application/xml", "application/javascript", "application/x-javascript"}:
		return True
	return mime.endswith(("+json", "+xml"))


def _declared_size(response: httpx.Response, maximum: int) -> None:
	"""Reject an oversized Content-Length before reading the body. 在读取正文前拒绝超限 Content-Length。"""
	value = response.headers.get("content-length")
	if value is None:
		return
	try:
		size = int(value)
	except ValueError as exc:
		raise WebFetchError("Invalid Content-Length") from exc
	if size < 0:
		raise WebFetchError("Invalid Content-Length")
	if size > maximum:
		raise WebFetchError(f"Response too large (exceeds {maximum} byte limit)")


async def _read_body(response: httpx.Response, maximum: int) -> bytes:
	"""Read a response without exceeding the configured byte limit. 在配置字节上限内读取响应。"""
	body = bytearray()
	async for chunk in response.aiter_bytes():
		if len(body) + len(chunk) > maximum:
			raise WebFetchError(f"Response too large (exceeds {maximum} byte limit)")
		body.extend(chunk)
	return bytes(body)


def _convert(content: str, content_type: str, output_format: str) -> str:
	"""Convert HTML only when Markdown or text output is requested. 仅在请求 Markdown 或文本时转换 HTML。"""
	if "text/html" not in content_type.lower() and "application/xhtml+xml" not in content_type.lower():
		return content
	if output_format == "markdown":
		return html_to_markdown(content)
	if output_format == "text":
		return html_to_text(content)
	return content


def _bounded_output(output: str, maximum: int) -> tuple[str, bool]:
	"""Cap converted output without splitting a UTF-8 character. 在不拆分 UTF-8 字符的前提下限制转换后输出。"""
	encoded = output.encode("utf-8")
	if len(encoded) <= maximum:
		return output, False
	return encoded[:maximum].decode("utf-8", errors="ignore"), True
