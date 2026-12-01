"""Builtin static declarations; no plugin construction. 内置静态声明，不构造插件。"""

from axc_agent_engine.plugins.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS: dict[str, tuple[ToolDeclaration, ...]] = {
	"builtin_tools": (
		ToolDeclaration(
			"tool_search",
			"搜索延迟工具",
			"",
			"safe",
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
			description="Return the current UTC timestamp and the requested timezone label. This is read-only.",
		),
		ToolDeclaration(
			"file_read",
			"读取文件",
			"file_read",
			"safe",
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
			description=(
				"List entries in a workspace directory, optionally recursively. Returns relative paths and entry "
				"metadata."
			),
		),
		ToolDeclaration(
			"file_grep",
			"搜索文件内容",
			"file_read",
			"safe",
			description="Search workspace files for matching text and return matching lines with file paths.",
		),
		ToolDeclaration(
			"file_glob",
			"匹配文件路径",
			"file_read",
			"safe",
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
			description=(
				"Return a workspace directory tree up to the requested depth, excluding configured ignored names."
			),
		),
		ToolDeclaration(
			"file_info",
			"查看文件信息",
			"file_read",
			"safe",
			description="Return metadata for an existing workspace path without modifying it.",
		),
		ToolDeclaration(
			"file_write",
			"写入文件",
			"file_write",
			"safe",
			produces_file_changes=True,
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
			description="Search stored artifact text for a query and return matching locations and excerpts.",
		),
		ToolDeclaration(
			"artifact_page",
			"分页读取附件",
			"",
			"safe",
			description=(
				"Read one page of an existing artifact and return the requested content slice and paging metadata."
			),
		),
	),
	"collaboration": (
		ToolDeclaration(
			"reconcile_task",
			"核对任务写入",
			"task_reconcile",
			"moderate",
			description="Reconcile a blocked descendant after successful read-only tools verify the actual external "
			"state. Supply current-attempt evidence collected after blocking and classify every unknown write. "
			"safe_to_retry requires all effects not_applied and remaining attempts; stop_with_known_effects "
			"stops the task without replay, preserving applied or partial effects. Descendants must be settled first. "
			"Never guess, reconcile yourself, ancestors or siblings. Only an engine-created root reconciliation "
			"run may reconcile its own root. Host approval policy applies. Returns authoritative state and evidence.",
		),
		ToolDeclaration(
			"agent_list",
			"列出智能体",
			"agent_call",
			"safe",
			description=(
				"List agents available for delegation and their host-provided descriptions. Use this to select a "
				"permitted delegate; listing an agent does not create or execute a task. Returns agent names and "
				"descriptions unchanged."
			),
		),
		ToolDeclaration(
			"delegate_task",
			"委派契约任务",
			"agent_call",
			"moderate",
			description=(
				"Delegate part of the current parent task to another agent by submitting a child task contract. "
				"The child receives the original requirement text. Its objective is subordinate to those "
				"requirements and inherited constraints and cannot override them. Encode completion criteria in "
				"output_schema and acceptance checks, not only in objective. Inherited constraint IDs must not be "
				"repeated or overridden. Use only persisted dependency IDs, or IDs in the same atomic batch. "
				"Returns the authoritative task record; submission is not acceptance. Do not use the child result "
				"as a delivery basis until its status is accepted."
				' For artifact-valued output_schema use {"$ref":"#/$defs/ArtifactRef"} directly or in a property '
				"or items schema. The engine freezes the canonical definition in the contract; do not handwrite "
				"or override the reference structure."
			),
		),
		ToolDeclaration(
			"inspect_task",
			"查询契约任务",
			"agent_call",
			"safe",
			description=(
				"Read the authoritative persisted record of an existing task in the current task subtree. Use "
				"this to inspect current status, candidate results and verification records without waiting. Do "
				"not query ancestors, siblings or tasks outside this subtree. Returns the actual task record; "
				"candidate claims do not establish acceptance."
			),
		),
		ToolDeclaration(
			"wait_task",
			"等待契约任务",
			"agent_call",
			"moderate",
			description=(
				"Wait for a persisted descendant task to reach a terminal state, or until timeout. Use after "
				"submitting work; do not wait on the current task, an ancestor, a sibling or a nonexistent task. "
				"Returns the authoritative task record, including status and verification records. A timeout may "
				"return a nonterminal state. candidate.output is a candidate claim, not authoritative status; use "
				"verifications for independent acceptance evidence."
			),
		),
		ToolDeclaration(
			"cancel_task",
			"取消契约任务",
			"agent_call",
			"moderate",
			description=(
				"Request cancellation of a descendant task using its observed expected_version and a reason. Use "
				"when its remaining work is no longer needed; do not cancel ancestors, siblings or the current "
				"task. Returns the actual persisted state. A cancellation request is not proof of completed "
				"cancellation; inspect the returned status and reconciliation requirements."
			),
		),
		ToolDeclaration(
			"publish_task_artifact",
			"发布任务产物",
			"agent_call",
			"moderate",
			description=(
				"Publish content produced by the current task attempt as an immutable artifact. Use after "
				"creating an artifact, not to invent a reference to an existing or unpublished resource. Returns "
				"the complete ArtifactRef with scope, identity, producer, hash, size and media type. Copy every "
				"returned field exactly when submitting or forwarding the artifact; never handwrite or guess IDs, "
				"hashes or producer identities. Publication alone does not establish task acceptance."
			),
		),
	),
	"cost_statistics": (
		ToolDeclaration(
			"cost_statistics",
			"查看用量统计",
			"",
			"safe",
			description=(
				"Return token usage statistics for the current execution. This read-only tool does not block "
				"execution, select a fallback model or charge fees."
			),
		),
	),
	"graph": (
		ToolDeclaration(
			"graph_search",
			"搜索知识图谱",
			"graph_read",
			"safe",
			description=(
				"Search the configured knowledge graph for matching entities and relations. Returns matching records."
			),
		),
		ToolDeclaration(
			"graph_upsert_entity",
			"更新图谱实体",
			"graph_write",
			"moderate",
			description=(
				"Create or update a graph entity using the supplied name, type, aliases and metadata. Returns the "
				"persisted entity."
			),
		),
		ToolDeclaration(
			"graph_upsert_relation",
			"更新图谱关系",
			"graph_write",
			"moderate",
			description="Create or update a relation between graph entities. Returns the persisted relation.",
		),
		ToolDeclaration(
			"graph_get_entity",
			"读取图谱实体",
			"graph_read",
			"safe",
			description="Read a graph entity by its identifier. Returns its stored fields and requested metadata.",
		),
		ToolDeclaration(
			"graph_get_relation",
			"读取图谱关系",
			"graph_read",
			"safe",
			description="Read a graph relation by its identifier. Returns its stored fields and requested metadata.",
		),
		ToolDeclaration(
			"graph_list_entities",
			"列出图谱实体",
			"graph_read",
			"safe",
			description="List graph entities matching the supplied filters and pagination limits.",
		),
		ToolDeclaration(
			"graph_delete_entity",
			"删除图谱实体",
			"graph_delete",
			"dangerous",
			description=(
				"Delete a graph entity by its identifier under the host permission policy. Returns the deletion "
				"outcome."
			),
		),
		ToolDeclaration(
			"graph_list_relations",
			"列出图谱关系",
			"graph_read",
			"safe",
			description="List graph relations matching the supplied filters and pagination limits.",
		),
		ToolDeclaration(
			"graph_delete_relation",
			"删除图谱关系",
			"graph_delete",
			"dangerous",
			description=(
				"Delete a graph relation by its identifier under the host permission policy. Returns the deletion "
				"outcome."
			),
		),
		ToolDeclaration(
			"graph_status",
			"查看图谱状态",
			"graph_read",
			"safe",
			description=(
				"Return graph configuration, available storage status and source information without modifying records."
			),
		),
		ToolDeclaration(
			"graph_reload_sources",
			"重新加载图谱数据源",
			"graph_write",
			"moderate",
			description=(
				"Reload configured graph sources into the graph store. Returns the reload outcome and source "
				"statistics."
			),
		),
		ToolDeclaration(
			"graph_export",
			"导出知识图谱",
			"graph_read",
			"safe",
			description="Export graph records in the requested supported representation. Returns the export payload.",
		),
	),
	"human_in_the_loop": (
		ToolDeclaration(
			"ask_human",
			"请求人工确认",
			"human_approval",
			"safe",
			description=(
				"Ask the user a question with optional choices and wait for a reply. Requires host request and "
				"response queues. Returns the answer or an explicit timeout error."
			),
		),
	),
	"knowledge": (
		ToolDeclaration(
			"knowledge_search",
			"搜索知识库",
			"knowledge_read",
			"safe",
			description=(
				"Search the configured knowledge base for relevant passages. Returns retrieved content and source "
				"information."
			),
		),
	),
	"memory": (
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
			description=(
				"Add an experience or lesson to the current authorized memory scope. Returns the stored record."
			),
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
	),
	"output_format": (
		ToolDeclaration(
			"output_format_validate",
			"校验输出格式",
			"output_validation",
			"safe",
			description=(
				"Validate a draft against the configured output format contract. Returns validation results; this "
				"does not establish independent business acceptance."
			),
		),
	),
	"sessions": (
		ToolDeclaration(
			"session_list",
			"列出会话",
			"session_read",
			"safe",
			description=(
				"List sessions visible to the current user, filtered by agent, title, status or update time. "
				"Returns session metadata."
			),
		),
		ToolDeclaration(
			"session_read",
			"读取会话",
			"session_read",
			"safe",
			description="Read another authorized session and return only user and assistant message text.",
		),
		ToolDeclaration(
			"session_send",
			"发送会话消息",
			"session_operate",
			"moderate",
			description=(
				"Send a message to another authorized session and return immediately. Completion is reported "
				"through a notification; sending is not completion."
			),
		),
		ToolDeclaration(
			"session_stop",
			"停止会话",
			"session_operate",
			"moderate",
			description=(
				"Stop the current run of another authorized session. An idle session is unchanged; sessions it "
				"delegated to are not stopped automatically. Returns the stop outcome."
			),
		),
		ToolDeclaration(
			"session_create",
			"创建会话",
			"session_operate",
			"moderate",
			description=(
				"Create a session for the specified agent, send its initial task and return the session ID "
				"immediately. Creation is not completion."
			),
		),
		ToolDeclaration(
			"session_watch",
			"订阅会话通知",
			"session_read",
			"safe",
			description=(
				"Subscribe to or unsubscribe from completion notifications for an authorized session. Returns "
				"subscription status."
			),
		),
		ToolDeclaration(
			"session_wait",
			"等待会话输入",
			"session_read",
			"safe",
			description=(
				"Wait for new input in the current session, including user messages or background session "
				"completion notices. Returns whether the wait timed out."
			),
		),
	),
	"skill": (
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
	),
	"swarm": (
		ToolDeclaration(
			"delegate_tasks",
			"分派多智能体任务",
			"agent_call",
			"moderate",
			description=(
				"Atomically submit a batch of child task contracts and their dependency graph, then wait for "
				"their outcomes. Original requirements and inherited constraints remain authoritative. Encode "
				"completion criteria in each output_schema and acceptance checks. Only persisted IDs or IDs in "
				"this batch may be dependencies. Returns authoritative task records; retain failures, unknown "
				"states and limitations, and use only accepted results as delivery evidence."
				' For artifact-valued output_schema use {"$ref":"#/$defs/ArtifactRef"} directly or in a property '
				"or items schema. The engine freezes the canonical definition in the contract; do not handwrite "
				"or override the reference structure."
			),
		),
	),
	"tracing": (
		ToolDeclaration(
			"trace_status",
			"查看追踪状态",
			"trace_read",
			"safe",
			description="Return tracing plugin status, configuration and write statistics.",
		),
		ToolDeclaration(
			"get_trace",
			"读取执行追踪",
			"trace_read",
			"safe",
			description="Read the recorded spans for a trace_id. Returns the span list.",
		),
		ToolDeclaration(
			"list_traces",
			"列出执行追踪",
			"trace_read",
			"safe",
			description="List summaries of recently collected traces.",
		),
	),
}

CAPABILITY_DECLARATIONS: dict[str, tuple[CapabilityDeclaration, ...]] = {
	"builtin_tools": (
		CapabilityDeclaration("file_read", "safe"),
		CapabilityDeclaration("file_write", "dangerous"),
		CapabilityDeclaration("http_request", "dangerous"),
		CapabilityDeclaration("pip_install", "dangerous"),
		CapabilityDeclaration("python_exec", "dangerous"),
		CapabilityDeclaration("shell", "dangerous"),
	),
	"collaboration": (CapabilityDeclaration("agent_call", "safe"), CapabilityDeclaration("task_reconcile", "moderate")),
	"cost_statistics": (),
	"graph": (
		CapabilityDeclaration("graph_delete", "dangerous"),
		CapabilityDeclaration("graph_read", "safe"),
		CapabilityDeclaration("graph_write", "moderate"),
	),
	"human_in_the_loop": (CapabilityDeclaration("human_approval", "safe"),),
	"knowledge": (CapabilityDeclaration("knowledge_read", "safe"),),
	"memory": (
		CapabilityDeclaration("memory_delete", "safe"),
		CapabilityDeclaration("memory_read", "safe"),
		CapabilityDeclaration("memory_write", "safe"),
	),
	"output_format": (CapabilityDeclaration("output_validation", "safe"),),
	"sessions": (
		CapabilityDeclaration("session_operate", "moderate"),
		CapabilityDeclaration("session_read", "safe"),
	),
	"skill": (
		CapabilityDeclaration("shell", "dangerous"),
		CapabilityDeclaration("skill_read", "safe"),
	),
	"swarm": (CapabilityDeclaration("agent_call", "safe"),),
	"tracing": (CapabilityDeclaration("trace_read", "safe"),),
}

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tools in TOOL_DECLARATIONS.values() for tool in tools}

TOOL_DESCRIPTIONS = {tool.name: tool.description for tools in TOOL_DECLARATIONS.values() for tool in tools}
