"""Decode standard JSON without Python-specific numeric literals. 解析标准 JSON，拒绝 Python 特有的数值字面量。"""

import json
from typing import Any, NoReturn


def parse_json(content: str) -> Any:
	"""Preserve standard JSON syntax and reject non-JSON constants. 保留标准 JSON 语法并拒绝非法常量。"""
	return json.loads(content, parse_constant=_reject_constant)


def _reject_constant(value: str) -> NoReturn:
	raise ValueError(f"Non-JSON numeric constant: {value}")
