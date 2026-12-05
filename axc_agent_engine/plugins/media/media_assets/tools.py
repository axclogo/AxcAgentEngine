"""Asset library tools with immutable file ownership. 带不可变文件归属的素材库工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import AssetImport


class Query(BaseModel):
	model_config = ConfigDict(extra="forbid")
	query: str = ""
	kind: str | None = None
	tag: str | None = None


class Identity(BaseModel):
	model_config = ConfigDict(extra="forbid")
	asset_id: str


class Update(Identity):
	expected_revision: int = Field(ge=1)
	changes: dict[str, JsonValue]


class Retain(BaseModel):
	model_config = ConfigDict(extra="forbid")
	owner: str
	asset_ids: tuple[str, ...]


class Empty(BaseModel):
	model_config = ConfigDict(extra="forbid")


DECLARATIONS = tuple(
	ToolDeclaration(
		f"media_assets_{name}",
		title,
		capability=f"media_assets_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		description=description,
		produces_file_changes=not read,
	)
	for name, title, description, read in (
		("import", "Import asset", "复制工作区素材到素材库，保留原文件并记录内容哈希与来源", False),
		("read", "Read asset", "读取素材不可变引用和元数据", True),
		("search", "Search assets", "按名称、类型和标签检索未归档素材", True),
		("update", "Update asset", "按预期版本更新标签、名称、许可或归档状态", False),
		("pin", "Retain assets", "按项目或制作归属保留素材，禁止宿主回收仍被引用的文件", False),
		("usage", "Storage usage", "读取工作区素材存储容量与剩余额度", True),
	)
)
CAPABILITIES = (
	CapabilityDeclaration("media_assets_read", "safe"),
	CapabilityDeclaration("media_assets_write", "moderate"),
)


def tools(service):
	async def import_file(args, context):
		return ToolOutput(
			content=(await service.import_file(AssetImport.model_validate(args))).model_dump(mode="json"),
			content_type="json",
		)

	def handler(operation, model):
		async def execute(args, context):
			values = model.model_validate(args).model_dump()
			result = operation(**values)
			if isinstance(result, BaseModel):
				result = result.model_dump(mode="json")
			elif isinstance(result, tuple):
				result = [item.model_dump(mode="json") for item in result]
			return ToolOutput(content=result, content_type="json")

		return execute

	bindings: tuple[tuple[type[BaseModel], Callable[..., Any]], ...] = (
		(AssetImport, import_file),
		(Identity, handler(service.read, Identity)),
		(Query, handler(service.search, Query)),
		(Update, handler(service.update, Update)),
		(Retain, handler(service.pin, Retain)),
		(Empty, handler(service.usage, Empty)),
	)
	return [
		ToolDefinition(
			name=item.name,
			display_name=item.display_name,
			description=item.description,
			parameters=model.model_json_schema(),
			execute=execute,
			is_read_only=item.risk_level == "safe",
			capability=item.capability,
			risk_level=item.risk_level,
			timeout=360,
		)
		for item, (model, execute) in zip(DECLARATIONS, bindings, strict=True)
	]
