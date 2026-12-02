"""sessions public tool contracts. sessions 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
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
		condition="sessions.allow_operate is true.",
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
		condition="sessions.allow_operate is true.",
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
		condition="sessions.allow_create is true.",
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
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("session_operate", "moderate"),
	CapabilityDeclaration("session_read", "safe"),
)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}
