"""sessions public tool contracts. sessions 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ConfigAvailability, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"session_list",
		"列出会话",
		"List sessions",
		"session_read",
		"safe",
		description="List sessions visible to the current user, filtered by agent, title, status or update time.",
		parameters={
			"type": "object",
			"properties": {
				"agent_name": {"type": "string", "description": "Agent name filter"},
				"status": {"type": "string", "description": "Status filter"},
				"title": {"type": "string", "description": "Title keyword"},
				"updated_after": {"type": "string", "description": "ISO 8601 lower bound"},
				"limit": {
					"type": "integer",
					"description": "Maximum results",
					"default": 20,
					"minimum": 1,
					"maximum": 50,
				},
			},
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"session_read",
		"读取会话",
		"Read session",
		"session_read",
		"safe",
		description="Read another authorized session and return only user and assistant message text.",
		parameters={
			"type": "object",
			"properties": {
				"session_id": {"type": "string", "description": "Target session ID"},
				"since": {"type": "string", "description": "Return messages after this ID"},
				"limit": {
					"type": "integer",
					"description": "Maximum messages",
					"default": 20,
					"minimum": 1,
					"maximum": 50,
				},
			},
			"required": ["session_id"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"session_send",
		"发送会话消息",
		"Send session message",
		"session_operate",
		"moderate",
		description="Send a message to another authorized session and return immediately.",
		parameters={
			"type": "object",
			"properties": {
				"session_id": {"type": "string", "description": "Target session ID"},
				"text": {"type": "string", "description": "Message text"},
			},
			"required": ["session_id", "text"],
		},
		invocation="agent",
		availability=ConfigAvailability("allow_operate", True),
	),
	ToolDeclaration(
		"session_stop",
		"停止会话",
		"Stop session",
		"session_operate",
		"moderate",
		description="Stop the current run of another authorized session.",
		parameters={
			"type": "object",
			"properties": {"session_id": {"type": "string", "description": "Target session ID"}},
			"required": ["session_id"],
		},
		invocation="agent",
		availability=ConfigAvailability("allow_operate", True),
	),
	ToolDeclaration(
		"session_create",
		"创建会话",
		"Create session",
		"session_operate",
		"moderate",
		description="Create a session for the specified agent, send its initial task and return immediately.",
		parameters={
			"type": "object",
			"properties": {
				"agent_name": {"type": "string", "description": "Agent name"},
				"text": {"type": "string", "description": "Initial task text"},
				"title": {"type": "string", "description": "Optional session title"},
			},
			"required": ["agent_name", "text"],
		},
		invocation="agent",
		availability=ConfigAvailability("allow_create", True),
	),
	ToolDeclaration(
		"session_watch",
		"订阅会话通知",
		"Watch session notifications",
		"session_read",
		"safe",
		description="Subscribe to or unsubscribe from completion notifications for an authorized session.",
		parameters={
			"type": "object",
			"properties": {
				"session_id": {"type": "string", "description": "Target session ID"},
				"enabled": {"type": "boolean", "description": "Subscribe or unsubscribe", "default": True},
			},
			"required": ["session_id"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"session_wait",
		"等待会话输入",
		"Wait for session input",
		"session_read",
		"safe",
		description="Wait for new input in the current session and return whether the wait timed out.",
		parameters={
			"type": "object",
			"properties": {
				"timeout_ms": {
					"type": "integer",
					"description": "Maximum wait in milliseconds",
					"default": 30000,
					"minimum": 1000,
					"maximum": 30000,
				}
			},
		},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("session_operate", "moderate"),
	CapabilityDeclaration("session_read", "safe"),
)
