"""webfetch public tool and capability contracts. webfetch 公开工具与能力契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"webfetch",
		"抓取网页",
		"Fetch webpage",
		"webfetch_read",
		description=(
			"Fetch one HTTP or HTTPS URL and return text, Markdown, or HTML. The tool is read-only, "
			"revalidates every redirect against the shared SSRF policy, and may externalize large output."
		),
		parameters={
			"type": "object",
			"properties": {
				"url": {"type": "string", "description": "HTTP or HTTPS URL to fetch"},
				"format": {"type": "string", "enum": ["text", "markdown", "html"], "default": "markdown"},
				"timeout": {"type": "integer", "minimum": 1, "maximum": 120, "description": "Optional timeout"},
			},
			"required": ["url"],
		},
		invocation="standalone",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("webfetch_read", "moderate"),)
