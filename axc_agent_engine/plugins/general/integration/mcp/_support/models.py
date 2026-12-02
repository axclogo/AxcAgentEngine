"""MCP client data models and errors. MCP 客户端的数据结构和错误类型。"""

from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict


class MCPConnectionConfig(TypedDict, total=False):
	"""Explicit connection settings; stdio needs command, HTTP/SSE need url. 显式连接配置；stdio 需 command，HTTP/SSE 需 url。"""

	name: str
	transport: Literal["stdio", "http", "streamable_http", "sse"]
	command: str
	args: list[str]
	cwd: str
	env: dict[str, str]
	url: str
	headers: dict[str, str]
	timeout: float
	connect_timeout: float
	list_timeout: float
	call_timeout: float


@dataclass(frozen=True)
class MCPTool:
	name: str
	description: str = ""
	input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
	annotations: dict[str, Any] = field(default_factory=dict)


class MCPTransportError(RuntimeError):
	"""Transport-level failure that may be retried safely for read-only calls. 只读调用可安全重试的传输层故障。"""


class MCPApplicationError(RuntimeError):
	"""Server-side JSON-RPC application error; do not retry implicitly. 服务端 JSON-RPC 应用错误应直接上报。"""
