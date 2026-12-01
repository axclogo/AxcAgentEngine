"""skill public tool contracts. skill 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"list_skills",
		"列出技能",
		"skill_read",
		"safe",
		description="List available skills, optionally filtered by a keyword. Returns matching skill metadata.",
	),
	ToolDeclaration(
		"load_skill",
		"加载技能",
		"skill_read",
		"safe",
		description="Load the detailed instructions for an available skill. Returns the skill content.",
	),
	ToolDeclaration(
		"skill_status",
		"查看技能状态",
		"skill_read",
		"safe",
		description="Return skill catalog status, configuration and recorded errors.",
	),
	ToolDeclaration(
		"reload_skills",
		"重新加载技能",
		"skill_read",
		"moderate",
		description="Rescan configured skill directories and reload the catalog. Returns the reload outcome.",
	),
	ToolDeclaration(
		"run_skill_script",
		"执行技能脚本",
		"shell",
		"dangerous",
		description=(
			"Execute a script from an authorized skill directory through the configured executor. Returns "
			"execution status and output."
		),
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("shell", "dangerous"),
	CapabilityDeclaration("skill_read", "safe"),
)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}
