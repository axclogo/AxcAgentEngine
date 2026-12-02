"""Validate declared parameter types and supported argument rules. 校验声明类型和已支持的参数规则。"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError as JsonSchemaError

from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.schema import ToolDefinition


class ToolArgumentValidator:
	def validate(self, tool_def: ToolDefinition, arguments: dict[str, Any]) -> str | None:
		schema = tool_def.parameters
		self.validate_schema(schema)
		required = schema.get("required", [])
		properties = schema.get("properties", {})
		for field_name in required:
			if field_name not in arguments:
				return f"Missing required parameter: {field_name}"
		for key, value in arguments.items():
			if key not in properties:
				continue
			error = self._validate_property(key, value, properties[key])
			if error:
				return error
		return None

	def _validate_property(self, key: str, value: Any, prop_schema: dict[str, Any] | bool) -> str | None:
		if isinstance(prop_schema, bool):
			return None if Draft202012Validator(prop_schema).is_valid(value) else f"Parameter '{key}' is not allowed"
		expected_type = prop_schema.get("type")
		if "type" in prop_schema and not Draft202012Validator({"type": expected_type}).is_valid(value):
			return f"Parameter '{key}' type mismatch: expected {expected_type}, got {type(value).__name__}"
		enum_values = prop_schema.get("enum")
		if enum_values is not None and not Draft202012Validator({"enum": enum_values}).is_valid(value):
			return f"Parameter '{key}' must be one of {enum_values}, got {value!r}"
		if isinstance(value, str):
			min_len = prop_schema.get("minLength")
			max_len = prop_schema.get("maxLength")
			if min_len is not None and len(value) < min_len:
				return f"Parameter '{key}' too short: minimum {min_len} chars"
			if max_len is not None and len(value) > max_len:
				return f"Parameter '{key}' too long: maximum {max_len} chars"
		if isinstance(value, (int, float)) and not isinstance(value, bool):
			minimum = prop_schema.get("minimum")
			maximum = prop_schema.get("maximum")
			if minimum is not None and value < minimum:
				return f"Parameter '{key}' below minimum: {minimum}"
			if maximum is not None and value > maximum:
				return f"Parameter '{key}' above maximum: {maximum}"
		return None

	@staticmethod
	def validate_schema(schema: dict[str, Any]) -> None:
		"""Reject invalid declarations before publication. 发布前拒绝非法声明。"""
		try:
			Draft202012Validator.check_schema(schema)
		except JsonSchemaError as error:
			raise SchemaError(f"Invalid tool parameter schema: {error.message}") from error
