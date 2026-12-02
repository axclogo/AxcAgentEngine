"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import ReviewRules


class ReviewRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	path: str
	rules: ReviewRules
	brief: str = ""


DECLARATIONS = (
	ToolDeclaration(
		"media_review_review",
		"Review",
		capability="media_review_read",
		risk_level="safe",
		description="返回绑定文件哈希的技术审查证据，语义审查需宿主提供审片器",
		produces_file_changes=False,
	),
)
CAPABILITIES = (CapabilityDeclaration("media_review_read", "safe"),)


def tools(service):
	async def review(arguments, context):
		request = ReviewRequest.model_validate(arguments)
		result = await service.review(request.path, request.rules, request.brief)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	bindings = ((review, ReviewRequest, True),)
	return [
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=request.model_json_schema(),
			execute=execute,
			is_read_only=read,
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=360,
		)
		for declaration, (execute, request, read) in zip(DECLARATIONS, bindings, strict=True)
	]
