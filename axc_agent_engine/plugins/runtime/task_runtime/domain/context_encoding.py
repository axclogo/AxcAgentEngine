"""Lossless local JSON references for model inputs only. 仅用于模型输入的无损本地 JSON 引用。"""

from copy import deepcopy
from itertools import groupby
from typing import Any

from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json

REFERENCE = "$context_ref"
LITERAL = "$context_literal"
TEXT = "$context_text"
MAX_TEXT_BYTES = 1000000


def _encode_text(value: str) -> Any:
	parts: list[Any] = []
	for line, lines in groupby(value.splitlines(keepends=True)):
		count = sum(1 for _ in lines)
		if count > 1:
			parts.append({"text": line, "repeat": count})
		elif parts and isinstance(parts[-1], str):
			parts[-1] += line
		else:
			parts.append(line)
	encoded = {TEXT: parts}
	if len(value.encode("utf-8")) <= MAX_TEXT_BYTES and len(canonical_json(encoded)) < len(canonical_json(value)):
		return encoded
	return value


def _decode_text(parts: Any) -> str:
	if not isinstance(parts, list):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Context text parts must be an array")
	result, size = [], 0
	for part in parts:
		if isinstance(part, str):
			text, count = part, 1
		elif isinstance(part, dict) and set(part) == {"text", "repeat"}:
			text, count = part["text"], part["repeat"]
		else:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Invalid context text segment")
		if not isinstance(text, str) or type(count) is not int or count < 1:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Invalid context text repetition")
		size += len(text.encode("utf-8")) * count
		if size > MAX_TEXT_BYTES:
			raise InvalidTaskError(TaskErrorCode.REQUIRED_INPUT_OVERFLOW, "Expanded context text exceeds byte limit")
		result.append(text * count)
	return "".join(result)


def _children(value: Any, path: str) -> list[tuple[str, Any]]:
	if isinstance(value, dict):
		return [(f"{path}/{key.replace('~', '~0').replace('/', '~1')}", value[key]) for key in sorted(value)]
	if isinstance(value, list):
		return [(f"{path}/{index}", item) for index, item in enumerate(value)]
	return []


def encode_context(value: Any, documents: dict[str, Any] | None = None) -> Any:
	"""Reference identical values, never summaries or guessed resources. 只引用相同值，不摘要或猜测资源。"""
	seen: dict[str, str] = {}
	for name, document in sorted((documents or {}).items()):
		pending = [(f"{name}#", document)]
		while pending:
			path, item = pending.pop()
			raw = canonical_json(item)
			if len(raw) >= 128:
				seen.setdefault(raw, path)
			pending.extend(reversed(_children(item, path)))

	def visit(item: Any, path: str) -> Any:
		raw = canonical_json(item)
		if raw in seen and len(canonical_json({REFERENCE: seen[raw]})) < len(raw):
			return {REFERENCE: seen[raw]}
		if len(raw) >= 128:
			seen.setdefault(raw, path)
		if isinstance(item, dict):
			if set(item) in ({REFERENCE}, {LITERAL}, {TEXT}):
				return {LITERAL: deepcopy(item)}
			return {
				key: visit(child, child_path)
				for key, (child_path, child) in zip(sorted(item), _children(item, path), strict=True)
			}
		if isinstance(item, list):
			return [visit(child, child_path) for child_path, child in _children(item, path)]
		if isinstance(item, str):
			return _encode_text(item)
		return item

	return visit(value, "#")


def _target(document: Any, pointer: str) -> Any:
	if pointer and not pointer.startswith("/"):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Invalid context reference pointer")
	for part in pointer.split("/")[1:]:
		key = part.replace("~1", "/").replace("~0", "~")
		try:
			if isinstance(document, list) and key.isdecimal() and str(int(key)) == key:
				document = document[int(key)]
			elif isinstance(document, dict):
				document = document[key]
			else:
				raise KeyError(key)
		except (KeyError, IndexError) as exc:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Missing context reference target") from exc
	return document


def decode_context(value: Any, documents: dict[str, Any] | None = None) -> Any:
	"""Resolve only explicit references to supplied request data. 仅解析指向已提供请求数据的显式引用。"""
	external = documents or {}

	def visit(item: Any, active: frozenset[str]) -> Any:
		if isinstance(item, dict) and set(item) == {TEXT}:
			return _decode_text(item[TEXT])
		if isinstance(item, dict) and set(item) == {LITERAL}:
			return deepcopy(item[LITERAL])
		if isinstance(item, dict) and set(item) == {REFERENCE}:
			ref = item[REFERENCE]
			if not isinstance(ref, str) or "#" not in ref or ref in active or len(active) >= 64:
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Invalid or cyclic context reference")
			name, pointer = ref.split("#", 1)
			if name:
				if name not in external:
					raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Unknown context reference document")
				return deepcopy(_target(external[name], pointer))
			return visit(_target(value, pointer), active | {ref})
		if isinstance(item, dict):
			return {key: visit(child, active) for key, child in item.items()}
		if isinstance(item, list):
			return [visit(child, active) for child in item]
		return item

	return visit(value, frozenset())
