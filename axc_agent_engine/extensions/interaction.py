"""Paired human requests on a single, finite outbound stream. 单一可结束出站流上的成对人工交互。"""

import asyncio
import math
import uuid
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict, cast

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from axc_agent_engine.extensions.errors import ExecutionTimeoutError, InvalidArgumentError, StateConflictError

RequestKind = Literal["approval_request", "question"]
CloseReason = Literal["timeout", "run_cancelled", "run_finished", "self_check_required"]
DecisionSource = Literal["human", "strategy"]


class InteractionRequestClosedError(StateConflictError, ValueError):
	"""The identified request no longer accepts a reply. 指定请求已结束或不存在，不能再回复。"""


class InteractionTimeoutError(ExecutionTimeoutError, TimeoutError):
	"""The human response deadline expired. 人工回复超过明确的等待时间。"""


class ApprovalReply(TypedDict):
	approved: bool
	reason: NotRequired[str]
	decision_source: NotRequired[DecisionSource]
	self_check_required: NotRequired[bool]


class QuestionReply(TypedDict):
	answer: str


class ApprovalRequest(TypedDict):
	type: Literal["approval_request"]
	request_id: str
	tool_name: str
	arguments: NotRequired[dict[str, Any]]
	risk_level: Literal["safe", "moderate", "dangerous", "blocked"]
	file_changes: NotRequired[list[dict[str, Any]]]
	reconciliation: NotRequired[dict[str, Any]]
	explanation: NotRequired[str]
	self_checked: NotRequired[bool]


class QuestionRequest(TypedDict):
	type: Literal["question"]
	request_id: str
	question: str
	options: NotRequired[list[str]]


class RequestClosed(TypedDict):
	type: Literal["request_closed"]
	request_id: str
	reason: CloseReason


class RunClosed(TypedDict):
	type: Literal["run_closed"]


InteractionMessage = ApprovalRequest | QuestionRequest | RequestClosed | RunClosed


class InteractionReply(TypedDict):
	request_id: str
	approved: NotRequired[bool]
	reason: NotRequired[str]
	answer: NotRequired[str]
	decision_source: NotRequired[DecisionSource]
	self_check_required: NotRequired[bool]


class _ApprovalReply(BaseModel):
	model_config = ConfigDict(extra="forbid", strict=True)
	approved: bool
	reason: str = ""
	decision_source: DecisionSource | None = None
	self_check_required: bool = False


class _QuestionReply(BaseModel):
	model_config = ConfigDict(extra="forbid", strict=True)
	answer: str

	@field_validator("answer")
	@classmethod
	def nonblank(cls, value: str) -> str:
		if not value.strip():
			raise ValueError("answer must be a nonempty string")
		return value


@dataclass(frozen=True)
class _Closed:
	reason: CloseReason


@dataclass(frozen=True)
class _Pending:
	kind: RequestKind
	future: asyncio.Future[dict | _Closed]


class InteractionChannel(AsyncIterator[InteractionMessage]):
	"""One run, one outbound consumer, exactly one terminal outcome per request. 单次运行、单个出站消费者、请求单次终结。"""

	def __init__(self) -> None:
		self._outbound: asyncio.Queue[InteractionMessage] = asyncio.Queue()
		self._pending: dict[str, _Pending] = {}
		self._run_id: str | None = None
		self._loop: asyncio.AbstractEventLoop | None = None
		self._closed = False
		self._exhausted = False
		self._receiving = False

	@property
	def closed(self) -> bool:
		return self._closed

	def _bind_run(self, run_id: str) -> None:
		"""Claim a fresh channel at run entry; sharing or reuse is forbidden. 运行入口领取新通道，禁止共享或复用。"""
		if self._run_id is not None or self._closed:
			raise StateConflictError("InteractionChannel is already bound or closed; create one per run")
		if not isinstance(run_id, str) or not run_id.strip():
			raise InvalidArgumentError("InteractionChannel requires a non-empty run_id")
		self._use_loop()
		self._run_id = run_id

	async def __anext__(self) -> InteractionMessage:
		self._use_loop()
		if self._exhausted:
			raise StopAsyncIteration
		if self._receiving:
			raise StateConflictError("InteractionChannel permits only one outbound consumer")
		self._receiving = True
		try:
			message = await self._outbound.get()
			self._exhausted = message["type"] == "run_closed"
			return message
		finally:
			self._receiving = False

	async def request_interaction(self, kind: RequestKind, fields: dict[str, Any], timeout: float) -> InteractionReply:
		"""Publish a request and await its correlated reply. 发出请求并等待同一 ID 的回复。"""
		self._require_owner()
		if self._closed:
			raise InteractionRequestClosedError("Interaction run is closed")
		if kind not in {"approval_request", "question"}:
			raise InvalidArgumentError("Unknown interaction request type")
		if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
			raise InvalidArgumentError("Interaction timeout must be finite and positive")
		if not isinstance(fields, dict):
			raise InvalidArgumentError(f"Interaction {kind} fields must be a dictionary")
		if fields.keys() & {"type", "request_id"}:
			raise InvalidArgumentError("Interaction request identity is assigned by the channel")
		required = "question" if kind == "question" else "tool_name"
		if not isinstance(fields.get(required), str) or not fields[required].strip():
			raise InvalidArgumentError(f"Interaction {kind} requires nonempty {required}")
		if kind == "approval_request" and fields.get("risk_level") not in ("safe", "moderate", "dangerous", "blocked"):
			raise InvalidArgumentError("Approval requests require risk_level: safe, moderate, dangerous or blocked")
		message = deepcopy(fields)
		request_id = uuid.uuid4().hex
		future: asyncio.Future[dict | _Closed] = asyncio.get_running_loop().create_future()
		self._pending[request_id] = _Pending(kind, future)
		self._outbound.put_nowait(cast(InteractionMessage, {**message, "type": kind, "request_id": request_id}))
		try:
			await asyncio.wait_for(asyncio.shield(future), timeout)
		except TimeoutError:
			self._close_request(request_id, "timeout")
		except asyncio.CancelledError:
			self._close_request(request_id, "run_cancelled")
			raise
		result = future.result()
		if isinstance(result, _Closed):
			if result.reason == "timeout":
				raise InteractionTimeoutError(f"Interaction request timed out: {request_id}")
			raise InteractionRequestClosedError(f"Interaction request closed: {request_id} ({result.reason})")
		return cast(InteractionReply, {"request_id": request_id, **result})

	def reply_to_request(self, request_id: str, *, reply: ApprovalReply | QuestionReply) -> None:
		"""Validate and consume a reply atomically on the run event loop. 在运行事件循环中原子校验并消费回复。"""
		self._require_owner()
		pending = self._pending.get(request_id)
		if pending is None:
			raise InteractionRequestClosedError(
				f"Interaction request does not exist or is already closed: {request_id}"
			)
		model = _ApprovalReply if pending.kind == "approval_request" else _QuestionReply
		try:
			payload = model.model_validate(reply).model_dump()
		except ValidationError as exc:
			raise InvalidArgumentError(f"Invalid reply for interaction request {request_id}: {exc}") from exc
		if payload.get("self_check_required") and payload["approved"]:
			raise InvalidArgumentError("A self-check request cannot also approve the tool call")
		del self._pending[request_id]
		if payload.get("self_check_required"):
			self._outbound.put_nowait(
				{"type": "request_closed", "request_id": request_id, "reason": "self_check_required"}
			)
		pending.future.set_result(payload)

	def _close_run(self, reason: Literal["run_cancelled", "run_finished"] = "run_finished") -> None:
		"""Finish pending requests before publishing the final run event. 先结束未决请求，再发出运行终结事件。"""
		self._require_owner()
		if reason not in {"run_cancelled", "run_finished"}:
			raise InvalidArgumentError("Invalid interaction run close reason")
		if self._closed:
			return
		self._closed = True
		for request_id in tuple(self._pending):
			self._close_request(request_id, reason)
		self._outbound.put_nowait({"type": "run_closed"})

	def _close_request(self, request_id: str, reason: CloseReason) -> None:
		pending = self._pending.pop(request_id, None)
		if pending is not None:
			self._outbound.put_nowait({"type": "request_closed", "request_id": request_id, "reason": reason})
			pending.future.set_result(_Closed(reason))

	def _require_owner(self) -> None:
		if self._run_id is None:
			raise StateConflictError("InteractionChannel must be used on its bound run event loop")
		self._use_loop()

	def _use_loop(self) -> None:
		loop = asyncio.get_running_loop()
		if self._loop is not None and self._loop is not loop:
			raise StateConflictError("InteractionChannel cannot cross event loops")
		self._loop = loop
