"""Paired human requests on a single, finite outbound stream. 单一可结束出站流上的成对人工交互。"""

import asyncio
import math
import uuid
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

RequestKind = Literal["approval_request", "question"]
CloseReason = Literal["timeout", "run_cancelled", "run_finished"]


class InteractionRequestClosedError(ValueError):
	"""The request cannot accept a reply. 请求不存在或已结束，不能再回复。"""


class _ApprovalReply(BaseModel):
	model_config = ConfigDict(extra="forbid", strict=True)
	approved: bool
	reason: str = ""


class _QuestionReply(BaseModel):
	model_config = ConfigDict(extra="forbid", strict=True)
	answer: str


@dataclass(frozen=True)
class _Closed:
	reason: CloseReason


@dataclass(frozen=True)
class _Pending:
	kind: RequestKind
	future: asyncio.Future[dict | _Closed]


class InteractionChannel(AsyncIterator[dict]):
	"""One run, one outbound consumer, exactly one terminal outcome per request. 单次运行、单个出站消费者、请求单次终结。"""

	def __init__(self) -> None:
		self._outbound: asyncio.Queue[dict] = asyncio.Queue()
		self._pending: dict[str, _Pending] = {}
		self._run_id: str | None = None
		self._loop: asyncio.AbstractEventLoop | None = None
		self._closed = False
		self._exhausted = False
		self._receiving = False

	@property
	def closed(self) -> bool:
		return self._closed

	def bind(self, run_id: str) -> None:
		"""Claim a fresh channel at run entry; sharing or reuse is forbidden. 运行入口领取新通道，禁止共享或复用。"""
		if self._run_id is not None or self._closed:
			raise RuntimeError("InteractionChannel is already bound or closed; create one per run")
		if not isinstance(run_id, str) or not run_id.strip():
			raise ValueError("InteractionChannel requires a non-empty run_id")
		self._use_loop()
		self._run_id = run_id

	async def __anext__(self) -> dict:
		self._use_loop()
		if self._exhausted:
			raise StopAsyncIteration
		if self._receiving:
			raise RuntimeError("InteractionChannel permits only one outbound consumer")
		self._receiving = True
		try:
			message = await self._outbound.get()
			self._exhausted = message["type"] == "run_closed"
			return message
		finally:
			self._receiving = False

	async def request(self, kind: RequestKind, fields: dict, timeout: float) -> dict:
		"""Publish a request and await its correlated reply. 发出请求并等待同一 ID 的回复。"""
		self._require_owner()
		if self._closed:
			raise InteractionRequestClosedError("Interaction run is closed")
		if kind not in {"approval_request", "question"}:
			raise ValueError("Unknown interaction request type")
		if not math.isfinite(timeout) or timeout <= 0:
			raise ValueError("Interaction timeout must be finite and positive")
		if fields.keys() & {"type", "request_id"}:
			raise ValueError("Interaction request identity is assigned by the channel")
		message = deepcopy(fields)
		request_id = uuid.uuid4().hex
		future: asyncio.Future[dict | _Closed] = asyncio.get_running_loop().create_future()
		self._pending[request_id] = _Pending(kind, future)
		self._outbound.put_nowait({**message, "type": kind, "request_id": request_id})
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
				raise TimeoutError(f"Interaction request timed out: {request_id}")
			raise InteractionRequestClosedError(f"Interaction request closed: {request_id} ({result.reason})")
		return {"request_id": request_id, **result}

	def reply(self, request_id: str, payload: dict) -> None:
		"""Validate and consume a reply atomically on the run event loop. 在运行事件循环中原子校验并消费回复。"""
		self._require_owner()
		pending = self._pending.get(request_id)
		if pending is None:
			raise InteractionRequestClosedError(
				f"Interaction request does not exist or is already closed: {request_id}"
			)
		model = _ApprovalReply if pending.kind == "approval_request" else _QuestionReply
		reply = model.model_validate(payload).model_dump()
		del self._pending[request_id]
		pending.future.set_result(reply)

	def close(self, reason: Literal["run_cancelled", "run_finished"] = "run_finished") -> None:
		"""Finish pending requests before publishing the final run event. 先结束未决请求，再发出运行终结事件。"""
		self._require_owner()
		if reason not in {"run_cancelled", "run_finished"}:
			raise ValueError("Invalid interaction run close reason")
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
			raise RuntimeError("InteractionChannel must be used on its bound run event loop")
		self._use_loop()

	def _use_loop(self) -> None:
		loop = asyncio.get_running_loop()
		if self._loop is not None and self._loop is not loop:
			raise RuntimeError("InteractionChannel cannot cross event loops")
		self._loop = loop
