"""Validate declared parameter schemas. 校验工具声明的参数 Schema。"""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError as JsonSchemaError

from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.schema import ToolDefinition


class ToolArgumentValidator:
	def validate(self, tool_def: ToolDefinition, arguments: dict[str, Any]) -> str | None:
		schema = tool_def.parameters
		self.validate_schema(schema)
		if schema.get("type") not in (None, "object") and not any(
			key in schema for key in ("properties", "required", "additionalProperties")
		):
			return None
		errors = sorted(
			Draft202012Validator(schema).iter_errors(arguments), key=lambda error: list(error.absolute_path)
		)
		if not errors:
			return None
		return self._message(errors[0], arguments, schema)

	@staticmethod
	def _message(error, arguments: dict[str, Any], schema: dict[str, Any]) -> str:
		while error.validator in ("anyOf", "oneOf") and error.context:
			error = max(error.context, key=lambda item: len(item.absolute_path))
		path = ".".join(str(part) for part in error.absolute_path)
		if not path and error.schema is False:
			path = next(
				(
					key
					for key, value in arguments.items()
					if value is error.instance and schema.get("properties", {}).get(key) is False
				),
				"",
			)
		if error.validator == "required":
			missing = next(name for name in error.validator_value if name not in error.instance)
			return f"Missing required parameter: {missing}"
		if error.validator == "type":
			expected = error.validator_value
			actual = type(error.instance).__name__
			return f"Parameter '{path}' type mismatch: expected {expected}, got {actual}"
		if error.validator == "enum":
			return f"Parameter '{path}' must be one of {error.validator_value}, got {error.instance!r}"
		if error.validator == "minLength":
			return f"Parameter '{path}' too short: minimum {error.validator_value} chars"
		if error.validator == "maxLength":
			return f"Parameter '{path}' too long: maximum {error.validator_value} chars"
		if error.validator == "minimum":
			return f"Parameter '{path}' below minimum: {error.validator_value}"
		if error.validator == "maximum":
			return f"Parameter '{path}' above maximum: {error.validator_value}"
		if error.validator == "minItems":
			return f"Parameter '{path}' must contain at least {error.validator_value} item(s)"
		if error.validator == "maxItems":
			return f"Parameter '{path}' must contain at most {error.validator_value} item(s)"
		if error.schema is False:
			return f"Parameter '{path}' is not allowed"
		return f"Invalid parameter '{path}': {error.message}"

	@staticmethod
	def validate_schema(schema: dict[str, Any]) -> None:
		"""Reject invalid declarations before publication. 发布前拒绝非法声明。"""
		try:
			Draft202012Validator.check_schema(schema)
		except JsonSchemaError as error:
			raise SchemaError(f"Invalid tool parameter schema: {error.message}") from error
