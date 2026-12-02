"""Canonical JSON and complete local schema validation. 规范 JSON 与完整的本地 Schema 验证。"""

import hashlib
import json
from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode


def canonical_json(value: Any) -> str:
	"""Serialize stable UTF-8 JSON text; reject non-JSON input without side effects. 输出稳定 JSON 文本；拒绝非法输入，无副作用。"""
	try:
		return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
	except (TypeError, ValueError) as exc:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Cannot serialize canonical JSON: {exc}") from exc


def content_hash(value: Any) -> str:
	return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def validate_schema(schema: dict) -> None:
	"""Only bundled Draft 2020-12 schemas can resolve references. 只允许内嵌的 2020-12 Schema 引用。"""
	try:
		canonical_json(schema)
		Draft202012Validator.check_schema(schema)
	except (SchemaError, TypeError, ValueError) as exc:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Invalid output schema: {exc}") from exc
	try:
		_check_references(schema)
	except (SchemaError, Unresolvable, RecursionError) as exc:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Invalid local schema reference: {exc}") from exc


def _check_references(schema: dict) -> None:
	resource = Resource.from_contents(schema, default_specification=DRAFT202012)
	resolver = Registry().with_resource("urn:task:output", resource).resolver("urn:task:output")
	pending, visited = [resource], set()
	while pending:
		current = pending.pop()
		if id(current.contents) in visited or isinstance(current.contents, bool):
			continue
		visited.add(id(current.contents))
		node = current.contents
		if "$id" in node:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Schema resource rebasing is forbidden")
		if "$schema" in node and node["$schema"] != "https://json-schema.org/draft/2020-12/schema":
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Only JSON Schema Draft 2020-12 is supported")
		for keyword in ("$ref", "$dynamicRef"):
			if keyword not in node:
				continue
			if not node[keyword].startswith("#"):
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "External schema references are forbidden")
			target = resolver.lookup(node[keyword]).contents
			Draft202012Validator.check_schema(target)
			pending.append(Resource.from_contents(target, default_specification=DRAFT202012))
		pending.extend(current.subresources())


def validate_output(value: Any, schema: dict) -> None:
	validate_schema(schema)
	try:
		canonical_json(value)
		Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(value)
	except (ValidationError, TypeError, ValueError, Unresolvable, RecursionError) as exc:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Invalid structured output: {exc}") from exc


def bind_artifact_schema(schema: dict) -> dict:
	"""Freeze the reserved local ArtifactRef definition before hashing. 在计算哈希前冻结保留的本地产物定义。"""
	from axc_agent_engine.plugins.runtime.task_runtime.models import ArtifactRef

	try:
		Draft202012Validator.check_schema(schema)
	except SchemaError as exc:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Invalid output schema: {exc}") from exc
	result = deepcopy(schema)
	pending = [Resource.from_contents(result, default_specification=DRAFT202012)]
	uses_reference = False
	for resource in pending:
		node = resource.contents
		if isinstance(node, bool):
			continue
		uses_reference |= node.get("$ref") == "#/$defs/ArtifactRef"
		pending.extend(resource.subresources())
	if uses_reference:
		definition = ArtifactRef.model_json_schema()
		definitions = result.setdefault("$defs", {})
		if "ArtifactRef" in definitions and definitions["ArtifactRef"] != definition:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, "Reserved ArtifactRef definition cannot be overridden"
			)
		definitions["ArtifactRef"] = definition
	validate_schema(result)
	return result


def nested_schema(schema: dict, pointer: str) -> dict:
	"""Rebase local JSON pointers when embedding a schema. 内嵌 Schema 时重定位本地引用。"""
	result = deepcopy(schema)
	namespace = "embedded_" + hashlib.sha256(pointer.encode()).hexdigest()[:16] + "_"
	pending = [Resource.from_contents(result, default_specification=DRAFT202012)]
	for resource in pending:
		node = resource.contents
		if isinstance(node, bool):
			continue
		for key in ("$ref", "$dynamicRef"):
			if key in node and node[key].startswith("#"):
				ref = node[key]
				node[key] = pointer + ref[1:] if ref == "#" or ref.startswith("#/") else "#" + namespace + ref[1:]
		for key in ("$anchor", "$dynamicAnchor"):
			if key in node:
				node[key] = namespace + node[key]
		pending.extend(resource.subresources())
	return result


def candidate_schema(output_schema: dict) -> dict:
	from axc_agent_engine.plugins.runtime.task_runtime.models import CandidateOutput

	schema = CandidateOutput.model_json_schema()
	schema["properties"]["output"] = nested_schema(output_schema, "#/properties/output")
	return schema
