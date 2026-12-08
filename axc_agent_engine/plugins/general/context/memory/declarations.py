"""memory public tool contracts. memory 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.plugins.general.context.memory._support.service import MemoryLayer

_IMPORTANCE = {
	"type": "number",
	"description": "Importance from 0.0 to 1.0",
	"minimum": 0,
	"maximum": 1,
	"default": 0.7,
}
_LAYER = {"type": "string", "enum": [item.value for item in MemoryLayer]}

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"memory_add",
		"添加记忆",
		"Add memory",
		"memory_write",
		"moderate",
		description="Add a memory to the current authorized scope. Returns the stored memory record.",
		parameters={
			"type": "object",
			"properties": {
				"content": {"type": "string", "description": "Content to remember"},
				"importance": _IMPORTANCE,
				"layer": {**_LAYER, "default": MemoryLayer.SEMANTIC.value},
				"fact_type": {"type": "string", "description": "Fact type", "default": "fact"},
			},
			"required": ["content"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_add_fact",
		"添加事实记忆",
		"Add fact memory",
		"memory_write",
		"moderate",
		description="Add a long-lived fact or preference to the current authorized memory scope.",
		parameters={
			"type": "object",
			"properties": {
				"content": {"type": "string", "description": "Fact content"},
				"importance": _IMPORTANCE,
				"fact_type": {"type": "string", "description": "Fact type", "default": "fact"},
			},
			"required": ["content"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_add_lesson",
		"添加经验记忆",
		"Add lesson memory",
		"memory_write",
		"moderate",
		description="Add an experience or lesson to the current authorized memory scope.",
		parameters={
			"type": "object",
			"properties": {
				"content": {"type": "string", "description": "Lesson content"},
				"importance": {**_IMPORTANCE, "default": 0.9},
			},
			"required": ["content"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_search",
		"搜索记忆",
		"Search memories",
		"memory_read",
		"safe",
		description="Search memories in the current authorized scope and return matching records.",
		parameters={
			"type": "object",
			"properties": {
				"query": {"type": "string", "description": "Search topic"},
				"layer": _LAYER,
				"top_k": {"type": "integer", "default": 5},
			},
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_list",
		"列出记忆",
		"List memories",
		"memory_read",
		"safe",
		description="List memories within the current authorized scope using the supplied filters.",
		parameters={
			"type": "object",
			"properties": {"layer": _LAYER, "limit": {"type": "integer", "default": 20}},
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_delete",
		"删除记忆",
		"Delete memory",
		"memory_delete",
		"dangerous",
		description="Delete a memory in the current authorized scope and return the deletion outcome.",
		parameters={
			"type": "object",
			"properties": {"id": {"type": "string", "description": "Memory ID"}},
			"required": ["id"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"memory_export",
		"导出记忆",
		"Export memories",
		"memory_read",
		"safe",
		description="Export memories from the current authorized scope and return the exported records.",
		parameters={"type": "object", "properties": {"layer": _LAYER}},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("memory_delete", "safe"),
	CapabilityDeclaration("memory_read", "safe"),
	CapabilityDeclaration("memory_write", "safe"),
)
