"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from axc_agent_engine.extensions.input import InputProviderResult


class PassthroughInputProvider:
	"""Default input provider that preserves message content. 保留原始消息内容的默认输入提供器。"""

	async def process(self, messages: list[dict[str, Any]], context: dict[str, Any]) -> InputProviderResult:
		return InputProviderResult(messages=deepcopy(messages))
