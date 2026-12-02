"""Program action metadata. 程序动作元数据。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"execute_code",
		"程序执行",
		"python_exec",
		"dangerous",
		description=(
			"Execute Python in the host-owned program runtime. "
			"Print necessary outputs; variables do not persist between calls."
		),
		condition="Selected strategy run only.",
	),
)
CAPABILITY_DECLARATIONS = (CapabilityDeclaration("python_exec", "dangerous"),)
