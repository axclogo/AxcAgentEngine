"""builtin_tools public tool contracts. builtin_tools 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"tool_search",
		"搜索延迟工具",
		"",
		"safe",
		condition="builtin_tools.defer is non-empty; added automatically, never accepted in load/defer.",
		description=(
			"Search configured deferred tools by name or description and activate matching tools for the next "
			"call. Returns tool names and model-facing descriptions."
		),
	),
	ToolDeclaration(
		"get_time",
		"获取时间",
		"",
		"safe",
		loadable=True,
		description="Return the current UTC timestamp and the requested timezone label. This is read-only.",
	),
	ToolDeclaration(
		"file_read",
		"读取文件",
		"file_read",
		"safe",
		loadable=True,
		description=(
			"Read a workspace file, optionally restricted to line ranges. Returns content, line ranges and a "
			"SHA-256 digest; oversized content requires artifact storage and returns a reference."
		),
	),
	ToolDeclaration(
		"file_list",
		"列出目录",
		"file_read",
		"safe",
		loadable=True,
		description=(
			"List entries in a workspace directory, optionally recursively. Returns relative paths and entry metadata."
		),
	),
	ToolDeclaration(
		"file_grep",
		"搜索文件内容",
		"file_read",
		"safe",
		loadable=True,
		description="Search workspace files for matching text and return matching lines with file paths.",
	),
	ToolDeclaration(
		"file_glob",
		"匹配文件路径",
		"file_read",
		"safe",
		loadable=True,
		description=(
			"Find workspace paths matching a glob pattern. Patterns must remain inside the workspace; returns "
			"matching entries."
		),
	),
	ToolDeclaration(
		"file_tree",
		"查看目录树",
		"file_read",
		"safe",
		loadable=True,
		description=(
			"Return a workspace directory tree up to the requested depth, excluding configured ignored names."
		),
	),
	ToolDeclaration(
		"file_info",
		"查看文件信息",
		"file_read",
		"safe",
		loadable=True,
		description="Return metadata for an existing workspace path without modifying it.",
	),
	ToolDeclaration(
		"file_write",
		"写入文件",
		"file_write",
		"safe",
		produces_file_changes=True,
		loadable=True,
		description=(
			"Create or replace a workspace file with UTF-8 text. An expected_sha256, when supplied, must "
			"match the existing file. Returns write details and a file change record; approval previews do "
			"not write files."
		),
	),
	ToolDeclaration(
		"file_append",
		"追加文件内容",
		"file_write",
		"safe",
		produces_file_changes=True,
		loadable=True,
		description=(
			"Append UTF-8 text to a workspace file. The create flag controls whether a missing file may be "
			"created. An expected_sha256 must match if supplied. Returns append details and a file change "
			"record."
		),
	),
	ToolDeclaration(
		"file_edit",
		"编辑文件",
		"file_write",
		"safe",
		produces_file_changes=True,
		loadable=True,
		description=(
			"Replace exact text in an existing UTF-8 workspace file. old_string must exist; multiple matches "
			"require replace_all. An expected_sha256 must match if supplied. Returns replacement counts and a "
			"file change record."
		),
	),
	ToolDeclaration(
		"http_request",
		"发送 HTTP 请求",
		"http_request",
		"safe",
		loadable=True,
		description=(
			"Send an HTTP request subject to the host network policy. Returns status, response headers and "
			"body; large responses may use artifact references."
		),
	),
	ToolDeclaration(
		"python_exec",
		"执行 Python",
		"python_exec",
		"safe",
		loadable=True,
		description=(
			"Execute Python code through the configured command executor in the workspace. Returns exit "
			"status, output and any output artifact references."
		),
	),
	ToolDeclaration(
		"shell",
		"执行命令",
		"shell",
		"safe",
		loadable=True,
		description=(
			"Execute a shell command through the configured command executor in the workspace. Returns exit "
			"status and output. Shell filesystem effects do not produce file change records."
		),
	),
	ToolDeclaration(
		"pip_install",
		"安装 Python 包",
		"pip_install",
		"safe",
		loadable=True,
		description=(
			"Install Python packages in the workspace virtual environment through the configured command "
			"executor. Returns installation status and output."
		),
	),
	ToolDeclaration(
		"artifact_read",
		"读取附件",
		"",
		"safe",
		loadable=True,
		description=(
			"Read an existing artifact by its stored ID, optionally selecting a supported range. Returns "
			"artifact content and metadata."
		),
	),
	ToolDeclaration(
		"artifact_search",
		"搜索附件",
		"",
		"safe",
		loadable=True,
		description="Search stored artifact text for a query and return matching locations and excerpts.",
	),
	ToolDeclaration(
		"artifact_page",
		"分页读取附件",
		"",
		"safe",
		loadable=True,
		description=(
			"Read one page of an existing artifact and return the requested content slice and paging metadata."
		),
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("file_read", "safe"),
	CapabilityDeclaration("file_write", "dangerous"),
	CapabilityDeclaration("http_request", "dangerous"),
	CapabilityDeclaration("pip_install", "dangerous"),
	CapabilityDeclaration("python_exec", "dangerous"),
	CapabilityDeclaration("shell", "dangerous"),
)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}
