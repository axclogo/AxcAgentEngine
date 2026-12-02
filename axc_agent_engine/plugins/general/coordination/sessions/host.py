"""Public session service and completion notice contracts. 公开宿主会话服务与完成通知契约。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote


@dataclass(frozen=True)
class SessionInfo:
	"""Summary of one host session. 宿主会话摘要。"""

	session_id: str
	agent_name: str
	title: str = ""
	status: str = "idle"
	updated_at: str = ""
	access: str = "none"
	last_message_id: str = ""
	scope: str = ""


@dataclass(frozen=True)
class SessionMessage:
	"""One durable text message in a session. 会话中的一条持久文本消息。"""

	message_id: str
	role: str
	text: str
	created_at: str = ""
	origin_session_id: str = ""


@dataclass(frozen=True)
class SessionCaller:
	"""Trusted identity of the session that invokes a tool. 调用工具的会话可信身份。"""

	session_id: str
	agent_name: str
	run_id: str = ""
	title: str = ""
	user_id: str = ""
	tenant_id: str = ""
	turn_origin: str = "user"
	provenance: dict[str, Any] = field(default_factory=dict)

	def to_dict(self) -> dict[str, Any]:
		"""Return the host-facing caller payload. 返回传给宿主的调用方数据。"""
		return {
			"session_id": self.session_id,
			"agent_name": self.agent_name,
			"run_id": self.run_id,
			"title": self.title,
			"user_id": self.user_id,
			"tenant_id": self.tenant_id,
			"turn_origin": self.turn_origin,
			"provenance": dict(self.provenance),
		}


@runtime_checkable
class SessionService(Protocol):
	"""Host-owned session storage, permissions and run control.
	宿主持有的会话存储、权限和运行控制。"""

	async def list_sessions(self, caller: dict[str, Any], filters: dict[str, Any]) -> list[SessionInfo]:
		"""List sessions visible to the caller. 列出调用方可见的会话。"""
		...

	async def read(
		self, caller: dict[str, Any], session_id: str, since: str | None, limit: int
	) -> list[SessionMessage]:
		"""Read committed text messages after a cursor. 读取游标之后的已提交文本消息。"""
		...

	async def send(self, caller: dict[str, Any], session_id: str, text: str, max_active: int) -> dict[str, Any]:
		"""Append a message and start or steer a run. 追加消息并启动或引导一次运行。"""
		...

	async def create(
		self, caller: dict[str, Any], agent_name: str, text: str, title: str, max_active: int
	) -> dict[str, Any]:
		"""Create a session and start its first run. 新建会话并启动首轮运行。"""
		...

	async def stop(self, caller: dict[str, Any], session_id: str) -> dict[str, Any]:
		"""Stop the target session's current run. 停止目标会话当前的运行。"""
		...

	async def watch(self, caller: dict[str, Any], session_id: str, enabled: bool) -> None:
		"""Subscribe or unsubscribe completion notices. 订阅或取消完成通知。"""
		...

	async def authorize(self, caller: dict[str, Any], session_id: str, level: str, cross_agent: bool) -> str:
		"""Return granted, denied or unavailable. 返回 granted、denied 或 unavailable。"""
		...


NOTICE_STATUSES = ("done", "cancelled", "error")
CALLER_STATES = ("idle", "running", "archived", "deleted")

_STATUS_LABELS = {"done": "已完成", "cancelled": "已停止", "error": "出错"}


def build_notice_id(target_session_id: str, target_run_id: str) -> str:
	"""Build the stable notice message id. 生成稳定的通知消息 ID。"""
	for value, name in ((target_session_id, "target_session_id"), (target_run_id, "target_run_id")):
		if not isinstance(value, str) or not value.strip():
			raise ValueError(f"{name} must be a nonempty string")
	return f"notice:{quote(target_session_id, safe='')}:{quote(target_run_id, safe='')}"


def format_completion_notice(
	*,
	title: str,
	agent_name: str,
	status: str,
	last_reply: str,
	max_chars: int = 4000,
) -> str:
	"""Render one completion notice for the caller session. 为发起方会话渲染完成通知。"""
	if not isinstance(title, str) or not isinstance(agent_name, str):
		raise TypeError("title and agent_name must be strings")
	if status not in NOTICE_STATUSES:
		raise ValueError(f"status must be one of {NOTICE_STATUSES}")
	if not isinstance(last_reply, str):
		raise TypeError("last_reply must be a string")
	if type(max_chars) is not int or max_chars < 0:
		raise ValueError("max_chars must be a nonnegative integer")
	if last_reply.strip():
		reply = last_reply if len(last_reply) <= max_chars else f"{last_reply[:max_chars]}…（已截断）"
	else:
		reply = "（没有回复内容）"
	return "\n".join(
		[
			f"后台会话「{title}」（{agent_name}）{_STATUS_LABELS[status]}。",
			reply,
			"除非你继续给它发消息，否则它不会再做别的事。",
		]
	)


def decide_notice_delivery(*, caller_state: str, auto_wakeups: int, max_wakeups: int) -> str:
	"""Choose how the host delivers one notice. 选择宿主投递一条通知的方式。

	Every notice that makes the caller execute another step increments
	auto_wakeups, whether it starts a new turn or injects into the running one.
	hold writes the notice but does not deliver it or start a turn.
	每条让发起方多执行一步的通知都计入 auto_wakeups，start 和 inject 都算；
	hold 只写入记录，不送入当前运行也不开启新一轮。"""
	if caller_state not in CALLER_STATES:
		raise ValueError(f"caller_state must be one of {CALLER_STATES}")
	for value, name in ((auto_wakeups, "auto_wakeups"), (max_wakeups, "max_wakeups")):
		if type(value) is not int or value < 0:
			raise ValueError(f"{name} must be a nonnegative integer")
	if caller_state in {"archived", "deleted"}:
		return "drop"
	if max_wakeups == 0 or auto_wakeups < max_wakeups:
		return "inject" if caller_state == "running" else "start"
	return "hold"


__all__ = [
	"CALLER_STATES",
	"NOTICE_STATUSES",
	"SessionCaller",
	"SessionInfo",
	"SessionMessage",
	"SessionService",
	"build_notice_id",
	"decide_notice_delivery",
	"format_completion_notice",
]
