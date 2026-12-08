"""skill public tool contracts. skill 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"list_skills",
		"列出技能",
		"List skills",
		"skill_read",
		"safe",
		description="List available skills, optionally filtered by a keyword. Returns matching skill metadata.",
		parameters={
			"type": "object",
			"properties": {"query": {"type": "string", "description": "Optional keyword", "default": ""}},
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"load_skill",
		"加载技能",
		"Load skill",
		"skill_read",
		"safe",
		description="Load the detailed instructions for an available skill. Returns the skill content.",
		parameters={
			"type": "object",
			"properties": {"skill_name": {"type": "string", "description": "Skill name"}},
			"required": ["skill_name"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"skill_status",
		"查看技能状态",
		"Show skill status",
		"skill_read",
		"safe",
		description="Return skill catalog status, configuration and recorded errors.",
		parameters={"type": "object", "properties": {}},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"reload_skills",
		"重新加载技能",
		"Reload skills",
		"skill_read",
		"moderate",
		description="Rescan configured skill directories and reload the catalog. Returns the reload outcome.",
		parameters={"type": "object", "properties": {}},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"run_skill_script",
		"执行技能脚本",
		"Run skill script",
		"shell",
		"dangerous",
		description="Execute a script from an authorized skill directory through the configured executor.",
		parameters={
			"type": "object",
			"properties": {
				"skill_name": {"type": "string", "description": "Skill name"},
				"script_name": {"type": "string", "description": "Script file name"},
				"args": {"type": "string", "description": "Script arguments", "default": ""},
			},
			"required": ["skill_name", "script_name"],
		},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("shell", "dangerous"),
	CapabilityDeclaration("skill_read", "safe"),
)
