"""Asset library tools with immutable file ownership. 带不可变文件归属的素材库工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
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
		title_en,
		capability=f"media_assets_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		description=description,
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=not read,
	)
	for name, title, title_en, description, read, model in (
		(
			"import",
			"导入素材",
			"Import asset",
			"Copy a workspace asset into the library with provenance and hash.",
			False,
			AssetImport,
		),
		("read", "读取素材", "Read asset", "Read an immutable asset reference and its metadata.", True, Identity),
		("search", "搜索素材", "Search assets", "Search unarchived assets by name, kind and tag.", True, Query),
		(
			"update",
			"更新素材",
			"Update asset",
			"Update tags, name, license or archive state at an expected revision.",
			False,
			Update,
		),
		(
			"pin",
			"保留素材",
			"Retain assets",
			"Retain assets for a project or production and prevent host reclamation.",
			False,
			Retain,
		),
		("usage", "存储用量", "Storage usage", "Read workspace asset capacity and remaining quota.", True, Empty),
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
		ToolDefinition.from_declaration(
			item,
			ToolExecution(execute=execute, is_read_only=item.risk_level == "safe", timeout=360),
		)
		for item, (_, execute) in zip(DECLARATIONS, bindings, strict=True)
	]
