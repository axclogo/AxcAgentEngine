"""Recipe tools never authorize generation or reconcile unknown writes. 配方工具不授予生成权限或核对未知写入。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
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
		description=description,
		capability=f"media_workflow_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		produces_file_changes=not read,
	)
	for name, title, description, read in (
		("save", "Save recipe", "保存校验后的无环媒体配方新版本，不改变已有执行", False),
		("recipe", "Read recipe", "读取媒体配方的指定版本", True),
		("start", "Instantiate recipe", "绑定可替换输入并创建固定版本执行，不授权生成费用", False),
		("read", "Read media workflow", "读取固定输入、原作业编号、已完成步骤与输出哈希", True),
		("pending_request", "Pending authorization", "读取需要宿主授权的精确生成请求", True),
		("advance", "Advance media workflow", "有限推进一次媒体加工或核对原生成作业，复用已完成产物", False),
		("cancel", "Cancel media workflow", "停止当前操作并取消已绑定生成作业，保留现有产物", False),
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
		ToolDefinition(
			name=item.name,
			display_name=item.display_name,
			description=item.description,
			parameters=model.model_json_schema(),
			execute=handler(operation, model, asynchronous),
			is_read_only=item.risk_level == "safe",
			capability=item.capability,
			risk_level=item.risk_level,
			timeout=360,
		)
		for item, (operation, model, asynchronous) in zip(DECLARATIONS, bindings, strict=True)
	]
