"""POR step event presentation policy. POR 步骤事件展示规则。"""

from axc_agent_engine.extensions.events import Event, EventType


def por_visible_event(event: Event) -> bool:
	return event.type in (
		EventType.THINKING_START,
		EventType.THINKING_DELTA,
		EventType.THINKING_END,
		EventType.TOOL_ARGS_PREVIEW,
	)
