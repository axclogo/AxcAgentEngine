"""Explicit models bound to one Agent. 显式绑定单个 Agent 的模型。"""

from __future__ import annotations

from dataclasses import dataclass

from axc_agent_engine.extensions.errors import ConfigError
from axc_agent_engine.extensions.model_provider import LLMProvider


@dataclass(frozen=True)
class AgentModels:
	"""Model objects bound to one Agent instance.
	中文：绑定到单个 Agent 实例的模型对象。"""

	default: LLMProvider
	utility: LLMProvider | None = None
	fallback: LLMProvider | None = None

	def __post_init__(self) -> None:
		if self.default is None:
			raise ConfigError("AgentModels.default is required")

	@property
	def utility_or_default(self) -> LLMProvider:
		return self.default if self.utility is None else self.utility
