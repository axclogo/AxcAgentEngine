"""Normalize tool execution context. 标准化工具执行上下文。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from axc_agent_engine.interaction import InteractionChannel
from axc_agent_engine.tasks.contracts import ReconciliationApproval

if TYPE_CHECKING:
	from axc_agent_engine.core.context import ExecutionContext
	from axc_agent_engine.storage.artifact_store import ArtifactStore


@dataclass
class ToolContext:
	"""Typed context passed to a tool invocation.
	传给所有工具 execute 函数的类型化上下文。"""

	reconciliation_approval: ReconciliationApproval | None = None
	approved_file_changes: list[dict] | None = None
	workspace: str = ""
	exec_ctx: ExecutionContext | None = None
	session_id: str = ""
	agent_name: str = ""
	tool_name: str = ""
	tool_call_id: str = ""
	interaction_channel: InteractionChannel | None = None

	@property
	def artifact_store(self) -> ArtifactStore | None:
		"""Get the host artifact store from execution services.
		从 ExecutionContext.services 获取 artifact_store。"""
		if self.exec_ctx and self.exec_ctx.services:
			return self.exec_ctx.services.artifact_store
		return None

	def to_dict(self) -> dict[str, Any]:
		"""Convert to the dictionary passed to a tool.
		转换成工具 execute 函数使用的 dict。"""
		return {
			"approved_file_changes": self.approved_file_changes,
			"reconciliation_approval": self.reconciliation_approval,
			"workspace": self.workspace,
			"exec_ctx": self.exec_ctx,
			"session_id": self.session_id,
			"agent_name": self.agent_name,
			"tool_name": self.tool_name,
			"tool_call_id": self.tool_call_id,
			"interaction_channel": self.interaction_channel,
			"artifact_store": self.artifact_store,
			"command_executor": self.exec_ctx.services.command_executor
			if self.exec_ctx and self.exec_ctx.services
			else None,
		}
