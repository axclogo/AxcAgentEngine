"""LLMProvider protocol — LLM 客户端抽象接口。

所有 provider 都返回标准化 LLMResponse / LLMStreamChunk。
core 层不能看到 OpenAI/Anthropic 等原始响应格式。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from axc_agent_engine.extensions.run_request import require_text

if TYPE_CHECKING:
	from axc_agent_engine.extensions.schema import LLMResponse, LLMStreamChunk
	from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig


@dataclass(frozen=True)
class ModelCallContext:
	"""Engine intent for provider routing and accounting, never a wire parameter. 用于路由和计费的调用意图，不是网络参数。"""

	purpose: str

	def __post_init__(self) -> None:
		require_text(self.purpose, "model call purpose")


@runtime_checkable
class LLMProvider(Protocol):
	"""LLM provider 协议，返回标准化响应类型。"""

	@property
	def model(self) -> str: ...

	@property
	def tool_name_mapping(self) -> ToolNameMappingConfig | None: ...

	async def chat(
		self,
		messages: list[dict],
		tools: list[dict] | None = None,
		*,
		context: ModelCallContext | None = None,
		**kwargs: Any,
	) -> LLMResponse: ...

	def stream(
		self,
		messages: list[dict],
		tools: list[dict] | None = None,
		*,
		context: ModelCallContext | None = None,
		**kwargs: Any,
	) -> AsyncIterator[LLMStreamChunk]: ...

	async def ask(self, prompt: str, **kwargs: Any) -> str: ...

	async def close(self) -> None: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
	"""Provider protocol for vector embeddings.
	向量操作使用的 Embedding provider 协议。"""

	async def embed(self, texts: list[str]) -> list[list[float]]: ...
	async def close(self) -> None: ...
