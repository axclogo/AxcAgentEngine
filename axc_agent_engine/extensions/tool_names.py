"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from dataclasses import dataclass

from axc_agent_engine.extensions.errors import InvalidArgumentError


class ToolNameMappingError(InvalidArgumentError):
	"""Raised when a tool name cannot be mapped safely. 无法安全映射工具名称。"""


@dataclass(frozen=True)
class ToolNameMappingConfig:
	"""Rules exposed by LLM providers for model-facing tool names. 供应方对工具调用名称的约束。"""

	pattern: str = r"^[a-zA-Z0-9_-]{1,64}$"
	replacement: str = "_"
	max_length: int = 64
	collision: str = "hash_suffix"
	case: str = "preserve"
