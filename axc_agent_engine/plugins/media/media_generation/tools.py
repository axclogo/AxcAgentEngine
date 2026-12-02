"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput


class JobRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	job_id: str


DECLARATIONS = (
	ToolDeclaration(
		"media_generation_read",
		"Read",
		capability="media_generation_read",
		risk_level="safe",
		description="读取宿主已授权的生成作业与费用回执",
		produces_file_changes=False,
	),
	ToolDeclaration(
		"media_generation_submit",
		"Submit",
		capability="media_generation_write",
		risk_level="moderate",
		description="提交宿主已授权的作业；未知结果不能再次提交，应先核对",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_generation_refresh",
		"Refresh",
		capability="media_generation_write",
		risk_level="moderate",
		description="查询供应商回执并保存进度，不重复提交生成请求",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_generation_cancel",
		"Cancel",
		capability="media_generation_write",
		risk_level="moderate",
		description="请求取消，外部效果未核实时保留待确认状态",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_generation_inspect",
		"核对生成回执",
		capability="media_generation_read",
		risk_level="safe",
		description="只读查询供应商真实回执，不修改作业；无回执仍表示未知，不能据此重新生成",
	),
)
CAPABILITIES = (
	CapabilityDeclaration("media_generation_write", "moderate"),
	CapabilityDeclaration("media_generation_read", "safe"),
)


def _handler(operation, synchronous):
	async def execute(arguments, context):
		request = JobRequest.model_validate(arguments)
		result = operation(request.job_id) if synchronous else await operation(request.job_id)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	return execute


def tools(service):
	bindings = (
		(service.read, True),
		(service.submit, False),
		(service.refresh, False),
		(service.cancel, False),
		(service.inspect, False),
	)
	return [
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=JobRequest.model_json_schema(),
			execute=_handler(operation, synchronous),
			is_read_only=declaration.risk_level == "safe",
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=360,
		)
		for declaration, (operation, synchronous) in zip(DECLARATIONS, bindings, strict=True)
	]
