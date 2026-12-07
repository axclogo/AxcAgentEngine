"""webfetch public tool and capability contracts. webfetch 公开工具与能力契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"webfetch",
		"抓取网页",
		"webfetch_read",
		"safe",
		description=(
			"Fetch one HTTP or HTTPS URL and return text, Markdown, or HTML. The tool is read-only, "
			"revalidates every redirect against the shared SSRF policy, and may externalize large output."
		),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("webfetch_read", "moderate"),)

TOOL_DESCRIPTIONS = {item.name: item.description for item in TOOL_DECLARATIONS}
