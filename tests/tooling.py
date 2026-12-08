"""Build declared tools for tests without repeating presentation metadata. 测试工具统一从声明构造，不重复展示元数据。"""

from collections.abc import Awaitable, Callable
from typing import Any

from axc_agent_engine.extensions.declarations import ToolAvailability, ToolDeclaration, ToolInvocation
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput


def declared_tool(
	name: str,
	*,
	display_name: str | None = None,
	display_name_en: str | None = None,
	description: str | None = None,
	parameters: dict[str, Any] | None = None,
	capability: str = "",
	risk_level: str = "safe",
	produces_file_changes: bool = False,
	invocation: ToolInvocation = "agent",
	availability: ToolAvailability = None,
	loadable: bool = False,
	execute: Callable[..., Awaitable[ToolOutput]] | None = None,
	preview: Callable[..., Awaitable[ToolOutput]] | None = None,
	on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
	ends_run: bool = False,
	tracks_effects: bool = True,
	orchestrates_tools: bool = False,
	validate_arguments: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
	is_read_only: bool = False,
	timeout: float | None = 120,
	orchestration_timeout: Callable[[dict[str, Any]], float] | None = None,
	deferred: bool = False,
) -> ToolDefinition:
	label = display_name if display_name is not None else name
	declaration = ToolDeclaration(
		name,
		label,
		display_name_en if display_name_en is not None else label,
		description=description if description is not None else name,
		parameters=parameters if parameters is not None else {"type": "object", "properties": {}},
		capability=capability,
		risk_level=risk_level,
		produces_file_changes=produces_file_changes,
		invocation=invocation,
		availability=availability,
		loadable=loadable,
	)
	execution = ToolExecution(
		execute=execute,
		preview=preview,
		on_call=on_call,
		ends_run=ends_run,
		tracks_effects=tracks_effects,
		orchestrates_tools=orchestrates_tools,
		validate_arguments=validate_arguments,
		is_read_only=is_read_only,
		timeout=timeout,
		orchestration_timeout=orchestration_timeout,
		deferred=deferred,
	)
	return ToolDefinition.from_declaration(declaration, execution)
