"""LLM 配置。"""

import math
from dataclasses import dataclass, field
from typing import Any

from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig


@dataclass
class LLMConfig:
	"""LLM 连接配置。"""

	base_url: str
	api_key: str
	model: str
	temperature: float = 0.7
	max_tokens: int | None = None
	timeout: int = 120
	extra_params: dict[str, Any] = field(default_factory=dict)
	tool_name_mapping: ToolNameMappingConfig | None = field(default_factory=ToolNameMappingConfig)
	max_concurrent_requests: int | None = None
	requests_per_minute: int | None = None
	rate_limit_queue_timeout: float | None = None

	def __post_init__(self) -> None:
		"""Validate explicit limits without inventing defaults. 验证明示限制，不补齐错误配置。"""
		_validate_limits(self.max_concurrent_requests, self.requests_per_minute, self.rate_limit_queue_timeout)
		if not isinstance(self.model, str) or not self.model.strip():
			raise InvalidArgumentError(f"LLMConfig.model must be a nonempty string: {self.model!r}")
		if self.max_tokens is not None and (type(self.max_tokens) is not int or self.max_tokens <= 0):
			raise InvalidArgumentError(f"LLMConfig.max_tokens must be a positive integer or None: {self.max_tokens!r}")
		if type(self.timeout) not in (int, float) or not math.isfinite(self.timeout) or self.timeout <= 0:
			raise InvalidArgumentError(f"LLMConfig.timeout must be finite and positive: {self.timeout!r}")
		if type(self.temperature) not in (int, float) or not math.isfinite(self.temperature):
			raise InvalidArgumentError(f"LLMConfig.temperature must be finite: {self.temperature!r}")


def _validate_limits(concurrent: int | None, rpm: int | None, timeout: float | None) -> None:
	for name, value in (("max_concurrent", concurrent), ("requests_per_minute", rpm)):
		if value is not None and (type(value) is not int or value <= 0):
			raise InvalidArgumentError(f"{name} must be a positive integer or None: {value!r}")
	if timeout is not None and (type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0):
		raise InvalidArgumentError(f"queue_timeout must be finite and positive or None: {timeout!r}")
