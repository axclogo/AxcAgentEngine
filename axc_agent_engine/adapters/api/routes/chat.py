"""OpenAI Chat Completions compatible API subset. 实现 OpenAI 聊天补全接口的子集。"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from axc_agent_engine.adapters.api.deps import HostState
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.extensions.schema import LLMMessage
from axc_agent_engine.plugin_support.streams import managed_stream

logger = logging.getLogger(__name__)


class ChatMessage(BaseModel):
	model_config = ConfigDict(extra="forbid")

	role: Literal["system", "developer", "user", "assistant", "tool"]
	content: str | list[dict[str, Any]]
	tool_calls: list[dict[str, Any]] = Field(default_factory=list)
	tool_call_id: str | None = None
	name: str | None = None


class ChatRequest(BaseModel):
	"""OpenAI Chat Completions compatible 请求。"""

	model_config = ConfigDict(extra="allow")

	model: str = ""
	agent: str = ""
	messages: list[ChatMessage]
	stream: bool = False
	session_id: str | None = None
	temperature: float | None = None
	max_tokens: int | None = None
	top_p: float | None = None
	stop: str | list[str] | None = None
	presence_penalty: float | None = None
	frequency_penalty: float | None = None
	seed: int | None = None
	user: str | None = None
	n: int | None = Field(default=None, ge=1, strict=True)
	tools: list[dict[str, Any]] | None = None
	tool_choice: str | dict[str, Any] | None = None
	response_format: dict[str, Any] | None = None
	stream_options: dict[str, StrictBool] | None = None


SUPPORTED_CHAT_PARAMETERS = frozenset(
	{
		"model",
		"agent",
		"messages",
		"stream",
		"session_id",
		"temperature",
		"max_tokens",
		"top_p",
		"stop",
		"presence_penalty",
		"frequency_penalty",
		"seed",
		"user",
		"response_format",
		"stream_options",
	}
)
UNSUPPORTED_CHAT_PARAMETERS = frozenset(
	{
		"n",
		"tools",
		"tool_choice",
	}
)
SUPPORTED_STREAM_OPTIONS = frozenset({"include_usage"})


class ChatOptionResolver:
	"""Extracts provider-facing options from the OpenAI-compatible request. 从兼容请求中提取模型供应方参数。"""

	_OPTION_FIELDS = (
		"temperature",
		"max_tokens",
		"top_p",
		"stop",
		"presence_penalty",
		"frequency_penalty",
		"seed",
		"user",
		"response_format",
	)

	def llm_options(self, request: ChatRequest) -> dict[str, Any]:
		return {field: value for field in self._OPTION_FIELDS if (value := getattr(request, field)) is not None}

	def agent_name(self, request: ChatRequest) -> str:
		return request.agent or request.model

	def stream_include_usage(self, request: ChatRequest) -> bool:
		return bool((request.stream_options or {}).get("include_usage", False))


class ChatSubsetValidator:
	"""Owns the explicit compatibility boundary for /v1/chat/completions. 界定聊天补全接口支持的请求和响应格式。"""

	def validate(self, request: ChatRequest) -> JSONResponse | None:
		extra_keys = sorted((request.model_extra or {}).keys())
		if extra_keys:
			return _unsupported_parameter_response(extra_keys[0])
		if request.n is not None and request.n > 1:
			return _unsupported_parameter_response("n", "暂不支持 n > 1")
		if request.tools is not None:
			return _unsupported_parameter_response("tools", "暂不支持请求级 tools；请在 Agent YAML 中定义工具")
		if request.tool_choice is not None:
			return _unsupported_parameter_response("tool_choice", "暂不支持 tool_choice")
		if request.stream_options:
			unsupported = sorted(set(request.stream_options) - SUPPORTED_STREAM_OPTIONS)
			if unsupported:
				return _unsupported_parameter_response(f"stream_options.{unsupported[0]}")
			if not request.stream:
				return _unsupported_parameter_response("stream_options", "stream_options 仅在 stream=true 时支持")
		return None


class ChatResponsePresenter:
	"""Formats OpenAI-compatible response envelopes and SSE chunks. 封装 OpenAI 兼容响应和 SSE 分块。"""

	def completion(
		self,
		request: ChatRequest,
		content: str,
		usage: dict[str, int],
		finish_reason: str = "stop",
	) -> dict[str, Any]:
		return {
			"id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
			"object": "chat.completion",
			"created": int(time.time()),
			"model": _CHAT_OPTIONS.agent_name(request),
			"choices": [
				{
					"index": 0,
					"message": {"role": "assistant", "content": content},
					"finish_reason": finish_reason,
				}
			],
			"usage": usage,
		}

	def chunk(
		self,
		resp_id: str,
		model: str,
		choices: list[dict[str, Any]],
		usage: dict[str, int] | None = None,
	) -> dict[str, Any]:
		chunk: dict[str, Any] = {
			"id": resp_id,
			"object": "chat.completion.chunk",
			"created": int(time.time()),
			"model": model,
			"choices": choices,
		}
		if usage is not None:
			chunk["usage"] = usage
		return chunk

	def tool_call_delta(self, index: int, call_id: str, name: str, arguments: str) -> dict[str, Any]:
		return {
			"index": index,
			"id": call_id,
			"type": "function",
			"function": {"name": name, "arguments": arguments},
		}

	def sse(self, data: dict[str, Any]) -> str:
		return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


_CHAT_OPTIONS = ChatOptionResolver()
_CHAT_VALIDATOR = ChatSubsetValidator()
_CHAT_PRESENTER = ChatResponsePresenter()


def _error_response(
	status: int,
	message: str,
	error_type: str = "invalid_request_error",
	code: str | None = None,
) -> JSONResponse:
	"""Return an OpenAI-style error object.
	返回 OpenAI-style error object。"""
	body: dict[str, Any] = {"error": {"message": message, "type": error_type, "param": None}}
	if code:
		body["error"]["code"] = code
	return JSONResponse(status_code=status, content=body)


def _unsupported_parameter_response(param: str, detail: str = "") -> JSONResponse:
	message = detail or f"Unsupported parameter: {param}"
	body = {
		"error": {
			"message": message,
			"type": "invalid_request_error",
			"param": param,
			"code": "unsupported_parameter",
		}
	}
	return JSONResponse(status_code=400, content=body)


def _capabilities() -> dict[str, Any]:
	"""Report supported API capabilities.
	返回当前 API 兼容子集，便于 SDK/调用方做能力探测。"""
	return {
		"object": "axc.api_capabilities",
		"openai_compatibility": {
			"api": "chat_completions",
			"level": "subset",
			"routes": ["/v1/chat/completions", "/v1/agents", "/v1/capabilities"],
		},
		"chat_completions": {
			"supported_parameters": sorted(SUPPORTED_CHAT_PARAMETERS),
			"unsupported_parameters": sorted(UNSUPPORTED_CHAT_PARAMETERS),
			"supported_stream_options": sorted(SUPPORTED_STREAM_OPTIONS),
			"request_level_tools": False,
			"tool_choice": False,
			"n_values": [1],
			"streaming": True,
			"sse_done_marker": True,
			"usage_in_stream": "stream_options.include_usage",
		},
		"agent_extensions": {
			"agent_field": True,
			"session_id": True,
			"tools_source": "Agent YAML and plugins",
		},
	}


def create_chat_router(state: HostState) -> APIRouter:
	router = APIRouter(tags=["chat"])

	@router.post("/v1/chat/completions")
	async def chat_completions(request: ChatRequest):
		agent_name = _CHAT_OPTIONS.agent_name(request)
		if not agent_name:
			return _error_response(400, "需要指定 agent 或 model 字段")
		unsupported = _CHAT_VALIDATOR.validate(request)
		if unsupported:
			return unsupported
		agent = await state.find_agent(agent_name)
		if not agent:
			return _error_response(404, f"Agent '{agent_name}' 不存在", error_type="not_found_error")
		messages = [LLMMessage(**m.model_dump()) for m in request.messages]
		if not any(m.role == "user" for m in messages):
			return _error_response(400, "messages 中没有 user 消息")
		llm_opts = _CHAT_OPTIONS.llm_options(request)
		if request.stream:
			return StreamingResponse(
				_stream_response(agent, messages, request, llm_opts),
				media_type="text/event-stream",
			)
		return await _sync_response(agent, messages, request, llm_opts)

	@router.get("/v1/agents")
	async def list_agents():
		return {"agents": state.list_agents()}

	@router.get("/v1/capabilities")
	async def capabilities():
		return _capabilities()

	return router


async def _sync_response(
	agent: Any,
	messages: list[LLMMessage],
	request: ChatRequest,
	llm_options: dict,
) -> dict | JSONResponse:
	"""Collect usage and combine stream events into one response.
	非流式响应：消费事件流并收集 usage。"""
	content = ""
	usage = _usage({})
	finish_reason = "stop"
	source = agent.stream_run(messages, session_id=request.session_id, options=RunOptions(model_options=llm_options))
	async with managed_stream(source):
		async for event in source:
			if event.type == EventType.COST_UPDATE:
				usage = _usage(event.metadata)
			elif event.type == EventType.DONE:
				content = event.content
				if "usage" in event.metadata:
					usage = _usage(event.metadata["usage"])
			elif event.type == EventType.CANCELLED:
				return _error_response(499, event.content, "cancelled_error", "run_cancelled")
			elif event.type == EventType.ERROR:
				return _error_response(500, event.content, "server_error")
	return _CHAT_PRESENTER.completion(request, content, usage, finish_reason)


def _usage(counters: dict) -> dict[str, int]:
	input_tokens = counters.get("input_tokens", 0)
	output_tokens = counters.get("output_tokens", 0)
	return {
		"prompt_tokens": input_tokens,
		"completion_tokens": output_tokens,
		"total_tokens": input_tokens + output_tokens,
	}


class _OpenAIStream:
	"""Translate engine events while retaining one response's state. 保留单次响应状态并转换引擎事件。"""

	def __init__(self, request: ChatRequest) -> None:
		self.response_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
		self.model = _CHAT_OPTIONS.agent_name(request)
		self.include_usage = _CHAT_OPTIONS.stream_include_usage(request)
		self.usage = _usage({})
		self.streamed: list[str] = []
		self.tool_previews: dict[str, int] = {}
		self.tool_count = 0

	def chunk(self, delta: dict, finish_reason: str | None = None) -> dict:
		return _CHAT_PRESENTER.chunk(
			self.response_id, self.model, [{"index": 0, "delta": delta, "finish_reason": finish_reason}]
		)

	def chunks(self, event: Event) -> list[dict]:
		chunks = []
		if event.type == EventType.COST_UPDATE:
			self.usage = _usage(event.metadata)
		elif event.type in {EventType.STREAM_START, EventType.PLAN_CREATED}:
			self.streamed.clear()
		elif event.type == EventType.STREAM_DELTA:
			self.streamed.append(event.content)
			chunks.append(self.chunk({"content": event.content}))
		elif event.type in {EventType.TOOL_CALL, EventType.TOOL_ARGS_PREVIEW}:
			if (delta := self._tool_delta(event)) is not None:
				chunks.append(self.chunk({"tool_calls": [delta]}))
		elif event.type in {EventType.DONE, EventType.ERROR, EventType.CANCELLED}:
			chunks.extend(self._terminal(event))
		if self.include_usage and event.type in {EventType.DONE, EventType.CANCELLED}:
			if "usage" in event.metadata:
				self.usage = _usage(event.metadata["usage"])
			chunks.append(_CHAT_PRESENTER.chunk(self.response_id, self.model, [], usage=self.usage))
		return chunks

	def _tool_delta(self, event: Event) -> dict | None:
		"""Emit each argument once, with response-wide indexes. 参数只发送一次，索引覆盖整个响应。"""
		preview = event.type == EventType.TOOL_ARGS_PREVIEW
		if event.tool_call_id in self.tool_previews:
			if preview:
				return {"index": self.tool_previews[event.tool_call_id], "function": {"arguments": event.content}}
			del self.tool_previews[event.tool_call_id]
			return None
		index = self.tool_count
		self.tool_count += 1
		if preview:
			self.tool_previews[event.tool_call_id] = index
		return _CHAT_PRESENTER.tool_call_delta(
			index=index,
			call_id=event.tool_call_id,
			name=event.tool_name,
			arguments=event.content if preview else json.dumps(event.arguments, ensure_ascii=False),
		)

	def _terminal(self, event: Event) -> list[dict]:
		if event.type == EventType.DONE:
			remaining = event.content.removeprefix("".join(self.streamed))
			chunks = [self.chunk({"content": remaining})] if remaining else []
			return [*chunks, self.chunk({}, "stop")]
		chunk = self.chunk({}, "error")
		chunk["axc_event"] = {"type": event.type.value, "data": {"content": event.content}}
		return [chunk]


async def _stream_response(agent: Any, messages: list[LLMMessage], request: ChatRequest, llm_options: dict):
	"""Stream OpenAI-compatible chunks and own the underlying iterator. 输出兼容 OpenAI 的分片并管理底层迭代器。"""
	presenter = _OpenAIStream(request)
	yield _CHAT_PRESENTER.sse(presenter.chunk({"role": "assistant"}))
	source = agent.stream_run(messages, session_id=request.session_id, options=RunOptions(model_options=llm_options))
	async with managed_stream(source):
		async for event in source:
			for chunk in presenter.chunks(event):
				yield _CHAT_PRESENTER.sse(chunk)
	yield "data: [DONE]\n\n"
