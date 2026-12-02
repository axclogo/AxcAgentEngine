"""Quotes are proposals; only the host grants spending authority. 报价只是提案，仅宿主授予费用权限。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.media.media_generation.contracts import GenerationRequest


class BatchRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	batch_id: str


DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		title,
		description=description,
		capability=f"media_generation_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		produces_file_changes=not read,
	)
	for name, title, description, read in (
		(
			"media_generation_propose",
			"Quote generation",
			"按精确模型、操作、素材和参数获取报价，不授权或发起收费生成",
			True,
		),
		("media_generation_batch_read", "Read generation batch", "读取已授权批次的固定作业编号及累计费用", True),
		(
			"media_generation_batch_advance",
			"Advance generation batch",
			"有限推进已授权批次，未知结果只核对原作业",
			False,
		),
		(
			"media_generation_batch_cancel",
			"Cancel generation batch",
			"请求取消批次，保留真实费用与结果未知的预留",
			False,
		),
	)
)


def tools(service):
	def handler(operation, model, synchronous=False):
		async def execute(args, context):
			request = model.model_validate(args)
			value = request if model is GenerationRequest else request.batch_id
			result = operation(value) if synchronous else await operation(value)
			content = (
				result.model_dump(mode="json")
				if isinstance(result, BaseModel)
				else [item.model_dump(mode="json") for item in result]
			)
			return ToolOutput(content=content, content_type="json")

		return execute

	bindings = (
		(service.propose, GenerationRequest, False),
		(service.read_batch, BatchRequest, True),
		(service.advance_batch, BatchRequest, False),
		(service.cancel_batch, BatchRequest, False),
	)
	return [
		ToolDefinition(
			name=item.name,
			display_name=item.display_name,
			description=item.description,
			parameters=model.model_json_schema(),
			execute=handler(operation, model, synchronous),
			is_read_only=item.risk_level == "safe",
			capability=item.capability,
			risk_level=item.risk_level,
			timeout=360,
		)
		for item, (operation, model, synchronous) in zip(DECLARATIONS, bindings, strict=True)
	]
