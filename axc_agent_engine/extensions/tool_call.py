"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.errors import HostActionRequiredError
from axc_agent_engine.kernel import ServiceKey

if TYPE_CHECKING:
	from axc_agent_engine.extensions.execution import ExecutionContext

from dataclasses import dataclass, field

from axc_agent_engine.extensions.approval import ToolApproval
from axc_agent_engine.extensions.schema import ToolDefinition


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


class FilePreviewError(HostActionRequiredError, ValueError):
	"""A dry run failed before requesting approval. 审批请求前试运行失败。"""


TOOL_PREVIEW = ServiceKey[Callable[["ExecutionContext", dict], Awaitable[list[dict]]]]("tools.preview")
