"""Host-visible compaction state and events. 面向宿主的压缩状态与事件。"""

from copy import deepcopy
from dataclasses import dataclass

from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext


@dataclass(frozen=True)
class CompactionState:
	summary: str
	rounds_covered: int
	round_count: int
	updated_at: float


def emit_compaction(ctx: ExecutionContext, event: Event) -> None:
	ctx.runtime.pending_events.append(event)
	if ctx.services.event_queue is not None:
		ctx.services.event_queue.put_nowait(deepcopy(event))
