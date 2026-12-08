"""Normalize tool execution context. 标准化工具执行上下文。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from axc_agent_engine.extensions.approval import ToolApproval
from axc_agent_engine.extensions.interaction import InteractionChannel

if TYPE_CHECKING:
	from axc_agent_engine.extensions.artifacts import ArtifactStore
	from axc_agent_engine.extensions.execution import ExecutionContext


@dataclass
class ToolContext:
	"""Typed context passed to a tool invocation. 传给所有工具 execute 函数的类型化上下文。"""

	approval: ToolApproval | None = None
	approved_file_changes: list[dict] | None = None
	workspace: str = ""
	exec_ctx: ExecutionContext | None = None
	session_id: str = ""
	agent_name: str = ""
	tool_name: str = ""
	tool_call_id: str = ""
	interaction_channel: InteractionChannel | None = None
	initiator: Literal["agent", "human"] = "agent"

	@property
	def artifact_store(self) -> ArtifactStore | None:
		"""Get the host artifact store from execution services. 从 ExecutionContext.services 获取 artifact_store。"""
		if self.exec_ctx and self.exec_ctx.services:
			return self.exec_ctx.services.artifact_store
		return None

	def to_dict(self) -> dict[str, Any]:
		"""Convert to the dictionary passed to a tool. 转换成工具 execute 函数使用的 dict。"""
		return {
			"approved_file_changes": self.approved_file_changes,
			"approval": self.approval,
			"workspace": self.workspace,
			"exec_ctx": self.exec_ctx,
			"session_id": self.session_id,
			"agent_name": self.agent_name,
			"tool_name": self.tool_name,
			"tool_call_id": self.tool_call_id,
			"interaction_channel": self.interaction_channel,
			"initiator": self.initiator,
			"artifact_store": self.artifact_store,
			"command_executor": self.exec_ctx.services.command_executor
			if self.exec_ctx and self.exec_ctx.services
			else None,
		}
