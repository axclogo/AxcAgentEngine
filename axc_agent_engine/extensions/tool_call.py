"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from axc_agent_engine.extensions.approval import ToolApproval
from axc_agent_engine.extensions.errors import HostActionRequiredError, InvalidArgumentError
from axc_agent_engine.extensions.interaction import InteractionChannel
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolArtifactRef
from axc_agent_engine.kernel import ServiceKey

if TYPE_CHECKING:
	from axc_agent_engine.extensions.execution import ExecutionContext


@dataclass(frozen=True)
class ToolCallOptions:
	"""Human-initiated invocation controls. 人工发起调用的控制选项。"""

	run_id: str | None = None
	interaction_channel: InteractionChannel | None = None
	initiator: Literal["human"] = "human"
	metadata: dict[str, Any] = field(default_factory=dict)

	def __post_init__(self) -> None:
		if not isinstance(self.metadata, dict):
			raise InvalidArgumentError("ToolCallOptions.metadata must be a dictionary")
		object.__setattr__(self, "metadata", deepcopy(self.metadata))
		if self.run_id is not None:
			from axc_agent_engine.extensions.run_request import require_identifier

			require_identifier(self.run_id, "run_id")
		if self.interaction_channel is not None and not isinstance(self.interaction_channel, InteractionChannel):
			raise InvalidArgumentError("ToolCallOptions.interaction_channel must be an InteractionChannel")
		if self.initiator != "human":
			raise InvalidArgumentError("ToolCallOptions.initiator must be 'human'")


@dataclass(frozen=True)
class ToolCallError:
	"""Stable manual-call failure code and human-readable reason. 手动调用失败码与可读原因。"""

	code: str
	reason: str


@dataclass(frozen=True)
class ToolCallResult:
	"""Result returned by Agent.call_tool and Host.call_tool. Agent 与 Host 手动工具调用的返回结果。"""

	run_id: str
	tool_call_id: str
	tool_name: str
	arguments: dict[str, Any]
	success: bool
	content: str | dict | list | None
	error: ToolCallError | None
	duration_ms: int
	artifacts: list[ToolArtifactRef]

	def __post_init__(self) -> None:
		object.__setattr__(self, "arguments", deepcopy(self.arguments))
		object.__setattr__(self, "content", deepcopy(self.content))
		object.__setattr__(
			self,
			"artifacts",
			[ToolArtifactRef.from_dict(artifact.to_dict()) for artifact in self.artifacts],
		)

	def to_dict(self) -> dict[str, Any]:
		return {
			"run_id": self.run_id,
			"tool_call_id": self.tool_call_id,
			"tool_name": self.tool_name,
			"arguments": deepcopy(self.arguments),
			"success": self.success,
			"content": deepcopy(self.content),
			"error": None if self.error is None else {"code": self.error.code, "reason": self.error.reason},
			"duration_ms": self.duration_ms,
			"artifacts": [artifact.to_dict() for artifact in self.artifacts],
		}


@dataclass
class ToolCallRuntime:
	"""Runtime context for one tool call. 单次工具调用的运行时上下文。"""

	name: str
	arguments: dict
	tool_call_id: str
	actor: str
	session_id: str
	tool_def: ToolDefinition | None = None
	argument_error: str = ""
	approval: ToolApproval = field(default_factory=ToolApproval)
	approved_file_changes: list[dict] | None = None
	approved_arguments: dict | None = None
	approval_preview: dict = field(default_factory=dict)
	initiator: Literal["agent", "human"] = "agent"
	explanation: str = ""
	risk_level: str = ""

	@property
	def effective_risk_level(self) -> str:
		return self.risk_level or (self.tool_def.risk_level if self.tool_def else "safe")


class FilePreviewError(HostActionRequiredError, ValueError):
	"""A dry run failed before requesting approval. 审批请求前试运行失败。"""


TOOL_PREVIEW = ServiceKey[Callable[["ExecutionContext", dict], Awaitable[list[dict]]]]("tools.preview")
