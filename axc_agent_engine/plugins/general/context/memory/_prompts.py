"""Memory extraction protocol. 记忆提取协议。"""

_EXTRACT_PROMPT = (
	"Extract facts worth retaining from the conversation, excluding temporary information.\n"
	"Return only a JSON array. Each item has content (non-empty string), importance (number from 0 to 1), "
	"and type (string, e.g. fact, preference or episodic). Return [] when there are no facts. "
	"Do not add Markdown fences, explanations or extra fields.\n\nConversation:\n{conversation}"
)
