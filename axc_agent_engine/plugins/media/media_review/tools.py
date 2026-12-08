"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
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
		"审查媒体",
		"Review media",
		"media_review_read",
		description="Return technical review evidence bound to the file hash; semantic review needs a host reviewer.",
		parameters=ReviewRequest.model_json_schema(),
		invocation="agent",
		availability=None,
	),
)
CAPABILITIES = (CapabilityDeclaration("media_review_read", "safe"),)


def tools(service):
	async def review(arguments, context):
		request = ReviewRequest.model_validate(arguments)
		result = await service.review(request.path, request.rules, request.brief)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	return [
		ToolDefinition.from_declaration(DECLARATIONS[0], ToolExecution(execute=review, is_read_only=True, timeout=360))
	]
