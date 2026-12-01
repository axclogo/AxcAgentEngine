"""memory public tool contracts. memory 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"memory_add",
		"添加记忆",
		"memory_write",
		"moderate",
		description="Add a memory to the current authorized scope. Returns the stored memory record.",
	),
	ToolDeclaration(
		"memory_add_fact",
		"添加事实记忆",
		"memory_write",
		"moderate",
		description=(
			"Add a long-lived fact or preference to the current authorized memory scope. Returns the stored record."
		),
	),
	ToolDeclaration(
		"memory_add_lesson",
		"添加经验记忆",
		"memory_write",
		"moderate",
		description=("Add an experience or lesson to the current authorized memory scope. Returns the stored record."),
	),
	ToolDeclaration(
		"memory_search",
		"搜索记忆",
		"memory_read",
		"safe",
		description="Search memories in the current authorized scope and return matching records.",
	),
	ToolDeclaration(
		"memory_list",
		"列出记忆",
		"memory_read",
		"safe",
		description="List memories within the current authorized scope using the supplied filters.",
	),
	ToolDeclaration(
		"memory_delete",
		"删除记忆",
		"memory_delete",
		"dangerous",
		description="Delete a memory in the current authorized scope and return the deletion outcome.",
	),
	ToolDeclaration(
		"memory_export",
		"导出记忆",
		"memory_read",
		"safe",
		description="Export memories from the current authorized scope and return the exported records.",
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("memory_delete", "safe"),
	CapabilityDeclaration("memory_read", "safe"),
	CapabilityDeclaration("memory_write", "safe"),
)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}
