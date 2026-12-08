"""Recipe tools never authorize generation or reconcile unknown writes. 配方工具不授予生成权限或核对未知写入。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import MediaRecipe


class RecipeIdentity(BaseModel):
	model_config = ConfigDict(extra="forbid")
	recipe_id: str
	revision: int | None = Field(default=None, ge=1)


class SaveRecipe(BaseModel):
	model_config = ConfigDict(extra="forbid")
	recipe: MediaRecipe
	expected_revision: int = Field(ge=0)


class StartRecipe(RecipeIdentity):
	revision: int = Field(ge=1)
	inputs: dict[str, JsonValue]


class RunIdentity(BaseModel):
	model_config = ConfigDict(extra="forbid")
	run_id: str


DECLARATIONS = tuple(
	ToolDeclaration(
		f"media_workflow_{name}",
		title,
		title_en,
		description=description,
		capability=f"media_workflow_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=not read,
	)
	for name, title, title_en, description, read, model in (
		(
			"save",
			"保存配方",
			"Save recipe",
			"Save a validated acyclic media recipe as a new version.",
			False,
			SaveRecipe,
		),
		("recipe", "读取配方", "Read recipe", "Read the requested media recipe revision.", True, RecipeIdentity),
		(
			"start",
			"实例化配方",
			"Instantiate recipe",
			"Bind replaceable inputs and create a fixed-version run without authorizing generation costs.",
			False,
			StartRecipe,
		),
		(
			"read",
			"读取媒体工作流",
			"Read media workflow",
			"Read fixed inputs, original job IDs, completed steps and output hashes.",
			True,
			RunIdentity,
		),
		(
			"pending_request",
			"待授权请求",
			"Pending authorization",
			"Read the exact generation request that needs host authorization.",
			True,
			RunIdentity,
		),
		(
			"advance",
			"推进媒体工作流",
			"Advance media workflow",
			"Advance one processing or reconciliation step while reusing completed outputs.",
			False,
			RunIdentity,
		),
		(
			"cancel",
			"取消媒体工作流",
			"Cancel media workflow",
			"Stop the current operation and cancel bound generation jobs while retaining outputs.",
			False,
			RunIdentity,
		),
	)
)
CAPABILITIES = (
	CapabilityDeclaration("media_workflow_read", "safe"),
	CapabilityDeclaration("media_workflow_write", "moderate"),
)


def tools(service):
	def handler(operation, model, asynchronous=False):
		async def execute(args, context):
			request = model.model_validate(args)
			result = await operation(**request.model_dump()) if asynchronous else operation(**request.model_dump())
			content = result.model_dump(mode="json") if isinstance(result, BaseModel) else result
			return ToolOutput(content=content, content_type="json")

		return execute

	def save(recipe, expected_revision):
		return service.save_recipe(MediaRecipe.model_validate(recipe), expected_revision)

	def start(recipe_id, revision, inputs):
		return service.start(service.read_recipe(recipe_id, revision), inputs)

	bindings: tuple[tuple[Callable[..., Any], type[BaseModel], bool], ...] = (
		(save, SaveRecipe, False),
		(service.read_recipe, RecipeIdentity, False),
		(start, StartRecipe, False),
		(service.read, RunIdentity, False),
		(service.pending_request, RunIdentity, False),
		(service.advance, RunIdentity, True),
		(service.cancel, RunIdentity, True),
	)
	return [
		ToolDefinition.from_declaration(
			item,
			ToolExecution(
				execute=handler(operation, model, asynchronous),
				is_read_only=item.risk_level == "safe",
				timeout=360,
			),
		)
		for item, (operation, model, asynchronous) in zip(DECLARATIONS, bindings, strict=True)
	]
