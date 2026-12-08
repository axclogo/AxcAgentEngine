"""Tests for #17 Tool argument validation."""

import pytest
from pydantic import BaseModel, TypeAdapter

from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import execute_tool
from axc_agent_engine.plugins.runtime.tool_runtime.tools.validation import ToolArgumentValidator
from tests.tooling import declared_tool


class TestValidateArguments:
	def setup_method(self):
		self.validator = ToolArgumentValidator()

	def _make_tool(self, parameters: dict) -> ToolDefinition:
		async def noop(args, ctx):
			return ToolOutput.text("ok")

		return declared_tool(name="test", parameters=parameters, execute=noop, display_name="测试工具")

	def test_no_schema(self):
		tool = self._make_tool({})
		assert self.validator.validate(tool, {"any": "thing"}) is None

	def test_non_object_schema(self):
		tool = self._make_tool({"type": "string"})
		assert self.validator.validate(tool, {}) is None

	def test_required_field_present(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
				"required": ["name"],
			}
		)
		assert self.validator.validate(tool, {"name": "hello"}) is None

	def test_required_field_missing(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
				"required": ["name"],
			}
		)
		err = self.validator.validate(tool, {})
		assert err is not None
		assert "Missing required parameter: name" in err

	def test_multiple_required_first_missing(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"a": {"type": "string"}, "b": {"type": "string"}},
				"required": ["a", "b"],
			}
		)
		err = self.validator.validate(tool, {"b": "val"})
		assert "Missing required parameter: a" in err

	def test_type_string_valid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
			}
		)
		assert self.validator.validate(tool, {"name": "hello"}) is None

	def test_type_string_invalid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
			}
		)
		err = self.validator.validate(tool, {"name": 123})
		assert err is not None
		assert "type mismatch" in err

	def test_type_integer_valid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"count": {"type": "integer"}},
			}
		)
		assert self.validator.validate(tool, {"count": 5}) is None

	def test_type_integer_invalid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"count": {"type": "integer"}},
			}
		)
		err = self.validator.validate(tool, {"count": "five"})
		assert "type mismatch" in err

	def test_type_number_accepts_int(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"val": {"type": "number"}},
			}
		)
		assert self.validator.validate(tool, {"val": 42}) is None

	def test_type_number_accepts_float(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"val": {"type": "number"}},
			}
		)
		assert self.validator.validate(tool, {"val": 3.14}) is None

	def test_type_boolean_valid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"flag": {"type": "boolean"}},
			}
		)
		assert self.validator.validate(tool, {"flag": True}) is None

	def test_type_boolean_invalid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"flag": {"type": "boolean"}},
			}
		)
		err = self.validator.validate(tool, {"flag": "yes"})
		assert "type mismatch" in err

	def test_type_array_valid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"items": {"type": "array"}},
			}
		)
		assert self.validator.validate(tool, {"items": [1, 2, 3]}) is None

	def test_type_array_invalid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"items": {"type": "array"}},
			}
		)
		err = self.validator.validate(tool, {"items": "not-array"})
		assert "type mismatch" in err

	def test_type_object_valid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"config": {"type": "object"}},
			}
		)
		assert self.validator.validate(tool, {"config": {"key": "val"}}) is None

	def test_type_object_invalid(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"config": {"type": "object"}},
			}
		)
		err = self.validator.validate(tool, {"config": [1, 2]})
		assert "type mismatch" in err

	def test_none_requires_explicit_nullable_type(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
			}
		)
		assert "type mismatch" in self.validator.validate(tool, {"name": None})

	@pytest.mark.parametrize("kind", ["custom_type", ["string", "custom_type"], [], None])
	def test_unknown_type_is_a_configuration_error(self, kind):
		tool = self._make_tool({"type": "object", "properties": {"x": {"type": "string"}}})
		object.__setattr__(tool.declaration, "parameters", {"type": "object", "properties": {"x": {"type": kind}}})
		with pytest.raises(SchemaError, match="Invalid tool parameter schema"):
			self.validator.validate(tool, {"x": "anything"})

	def test_generated_nested_schema_is_fully_enforced(self):
		class Arguments(BaseModel):
			items: list[str]
			count: int | None = None

		tool = self._make_tool(TypeAdapter(Arguments).json_schema())
		assert self.validator.validate(tool, {"items": ["ok"], "count": None}) is None
		assert "type mismatch" in self.validator.validate(tool, {"items": [1, {}]})
		assert self.validator.validate(tool, {"items": [], "count": "bad"}) is not None
		assert self.validator.validate(tool, {"items": [], "count": {}}) is not None

	def test_extra_fields_ignored(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
				"required": ["name"],
			}
		)
		assert self.validator.validate(tool, {"name": "ok", "extra": 123}) is None

	def test_empty_required_list(self):
		tool = self._make_tool(
			{
				"type": "object",
				"properties": {"name": {"type": "string"}},
				"required": [],
			}
		)
		assert self.validator.validate(tool, {}) is None


class TestExecuteToolValidation:
	@pytest.mark.asyncio
	async def test_validation_failure_returns_error_result(self):
		async def noop(args, ctx):
			return ToolOutput.text("ok")

		tool = declared_tool(
			name="test_tool",
			parameters={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
			execute=noop,
			display_name="测试工具",
		)
		result = await execute_tool(tool, {}, "call-1")
		assert not result.success
		assert "Missing required parameter: path" in result.error

	@pytest.mark.asyncio
	async def test_validation_success_executes_tool(self):
		async def echo(args, ctx):
			return ToolOutput.json_output(args)

		tool = declared_tool(
			name="echo",
			parameters={"type": "object", "properties": {"msg": {"type": "string"}}, "required": ["msg"]},
			execute=echo,
			display_name="测试工具",
		)
		result = await execute_tool(tool, {"msg": "hello"}, "call-2")
		assert result.success
		assert "hello" in result.context_view()

	@pytest.mark.asyncio
	async def test_no_execute_function(self):
		tool = declared_tool(name="broken", parameters={}, display_name="测试工具")
		result = await execute_tool(tool, {}, "call-3")
		assert not result.success
		assert "no execute function" in result.error

	@pytest.mark.asyncio
	async def test_type_mismatch_returns_error(self):
		async def noop(args, ctx):
			return ToolOutput.text("ok")

		tool = declared_tool(
			name="typed",
			parameters={"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
			execute=noop,
			display_name="测试工具",
		)
		result = await execute_tool(tool, {"count": "not-int"}, "call-4")
		assert not result.success
		assert "type mismatch" in result.error


@pytest.mark.parametrize("declared", ["str", ["string", "unknown"], []])
def test_direct_execution_validator_rejects_omitted_optional_type(declared):
	tool = declared_tool(name="write")
	object.__setattr__(tool.declaration, "parameters", {"type": "object", "properties": {"unit": {"type": declared}}})
	with pytest.raises(SchemaError, match="Invalid tool parameter schema"):
		ToolArgumentValidator().validate(tool, {})


@pytest.mark.parametrize(
	"choices,value,accepted",
	[
		([1], 1.0, True),
		([True], True, True),
		([None], None, True),
		([{"enabled": True}], {"enabled": 1}, False),
		([[1]], [True], False),
	],
)
def test_enum_rule_uses_json_value_equality(choices, value, accepted):
	tool = declared_tool(name="choice", parameters={"type": "object", "properties": {"value": {"enum": choices}}})
	assert (ToolArgumentValidator().validate(tool, {"value": value}) is None) is accepted


@pytest.mark.parametrize("value,accepted", [(1.0, True), (-2.0, True), (1.5, False), (True, False), (None, False)])
def test_integer_rule_uses_json_numeric_types(value, accepted):
	tool = declared_tool(name="integer", parameters={"type": "object", "properties": {"value": {"type": "integer"}}})
	assert (ToolArgumentValidator().validate(tool, {"value": value}) is None) is accepted
