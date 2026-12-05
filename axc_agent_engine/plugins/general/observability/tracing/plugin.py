"""Tracing 插件 — 引擎内标准链路追踪层。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import ConfigError, ErrorCategory, ErrorEnvelope
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.common import bounded_int, strict_bounded_int
from axc_agent_engine.plugins.general.observability.tracing.config_schema import TRACING_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.observability.tracing.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
	TOOL_DESCRIPTIONS,
)
from axc_agent_engine.plugins.general.observability.tracing.host import TraceExporter

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.tool_output import ToolOutput

logger = logging.getLogger(__name__)

_DEFAULT_REDACT_KEYS = {
	"api_key",
	"apikey",
	"authorization",
	"cookie",
	"password",
	"secret",
	"token",
}


class RedactionService:
	def __init__(self, redact_keys: set[str], stats: dict[str, int]) -> None:
		self.redact_keys = redact_keys
		self.stats = stats

	def redact(self, value: Any) -> Any:
		return _redact(value, self.redact_keys, self.stats)


class TraceSampler:
	def __init__(self, sample_rate: float, sample_errors: bool, slow_span_ms: int) -> None:
		self.sample_rate = sample_rate
		self.sample_errors = sample_errors
		self.slow_span_ms = slow_span_ms

	def sampled(self, trace_id: str) -> bool:
		return _sampled(trace_id, self.sample_rate)

	def should_emit(self, span: dict[str, Any], force_sample: bool) -> bool:
		if force_sample and self.sample_errors:
			return True
		if self.slow_span_ms and int(span.get("duration_ms", 0)) >= self.slow_span_ms:
			return True
		return bool(span.get("sampled", True))


@dataclass(frozen=True)
class SpanSpec:
	"""Span identity and parent relation. Span 标识与父级关系。"""

	span_type: str
	name: str
	parent_span_id: str | None = ""
	extra: dict[str, Any] | None = None


class SpanFactory:
	def new_span(self, exec_ctx: ExecutionContext, state: dict[str, Any], *, spec: SpanSpec) -> dict[str, Any]:
		root = state.get("root_span")
		parent_id = spec.parent_span_id if spec.parent_span_id != "" else (root.get("span_id") if root else None)
		metadata = exec_ctx.state.metadata
		model_info = exec_ctx.runtime.model_info
		agent_info = exec_ctx.runtime.agent_info
		span = {
			"trace_id": state.get("trace_id") or _trace_id(exec_ctx),
			"traceparent": state.get("traceparent", ""),
			"span_id": uuid.uuid4().hex[:16],
			"parent_span_id": parent_id,
			"type": spec.span_type,
			"name": spec.name,
			"start_time": time.time(),
			"agent_name": str(metadata.get("agent_name") or (agent_info.name if agent_info else "") or ""),
			"session_id": str(metadata.get("session_id") or (agent_info.session_id if agent_info else "") or ""),
			"run_id": str(metadata.get("run_id", "")),
			"workspace": str(exec_ctx.config.workspace or (agent_info.workspace if agent_info else "") or ""),
			"strategy": str((agent_info.strategy if agent_info else "") or metadata.get("strategy", "")),
			"model": model_info.active or model_info.default if model_info else "",
			"sampled": bool(state.get("sampled", True)),
			"metadata": _span_metadata(metadata),
		}
		if spec.extra:
			span.update(spec.extra)
		if root and span is not root:
			children = root.setdefault("children", [])
			children.append(span["span_id"])
		return span


class SpanEmitter:
	def __init__(self, plugin: TracingPlugin) -> None:
		self.plugin = plugin

	def emit(self, span: dict[str, Any], force_sample: bool = False) -> None:
		plugin = self.plugin
		if not plugin._should_emit(span, force_sample):
			plugin._stats["dropped"] += 1
			return
		plugin._stats["emitted"] += 1
		plugin._recent_spans.append(dict(span))
		if plugin._span_store is not None:
			plugin._schedule(plugin._save_span(span))
		if plugin._exporter is not None:
			result = plugin._exporter(dict(span))
			if hasattr(result, "__await__"):
				plugin._schedule(result)
		if plugin._callback is not None:
			plugin._callback(dict(span))
			return
		if plugin._output == "log":
			_log_span(span)


@dataclass(frozen=True)
class SpanOutcome:
	"""Span completion and sampling evidence. Span 完成与采样证据。"""

	duration_ms: int | None = None
	success: bool = True
	extra: dict[str, Any] | None = None
	error: dict[str, Any] | None = None
	force_sample: bool = False


class TracingPlugin(BasePlugin):
	"""Emit traces through host-owned stores and callbacks. 通过宿主持有的存储与回调导出追踪。"""

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 1
	config_schema = TRACING_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self._output = config.get("output", "log")
		self._include_args = config.get("include_arguments", False)
		self._include_result = config.get("include_result", False)
		self._sample_rate = _strict_float(config.get("sample_rate", 1.0), 0.0, 1.0, "tracing.sample_rate")
		self._sample_errors = config.get("sample_errors", True)
		self._slow_span_ms = strict_bounded_int(config.get("slow_span_ms", 0), 0, 3_600_000, "tracing.slow_span_ms")
		self._recent_limit = strict_bounded_int(config.get("recent_limit", 200), 1, 10_000, "tracing.recent_limit")
		self._queue_limit = strict_bounded_int(config.get("queue_limit", 1000), 1, 100_000, "tracing.queue_limit")
		self._redact_keys = {k.lower() for k in config.get("redact_keys", [])} | _DEFAULT_REDACT_KEYS
		self._audit_mode = config.get("audit_mode", False)
		self._exporter: TraceExporter | None = plugin_ctx.resources.get("tracing.exporter")
		self._callback: Callable[[dict], None] | None = None
		self._span_store = plugin_ctx.span_store
		self._kv_store = plugin_ctx.kv_store
		self._recent_spans: deque[dict[str, Any]] = deque(maxlen=self._recent_limit)
		self._pending_tasks: set[asyncio.Task] = set()
		self._task_errors: list[BaseException] = []
		self._stats: dict[str, int] = {"emitted": 0, "stored": 0, "dropped": 0, "failed": 0, "redacted": 0}
		self._redaction = RedactionService(self._redact_keys, self._stats)
		self._sampler = TraceSampler(self._sample_rate, self._sample_errors, self._slow_span_ms)
		self._span_factory = SpanFactory()
		self._span_emitter = SpanEmitter(self)

	def set_callback(self, callback: Callable[[dict], None]) -> None:
		self._callback = callback

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition(
				name="trace_status",
				display_name="查看追踪状态",
				description=TOOL_DESCRIPTIONS["trace_status"],
				parameters={"type": "object", "properties": {}},
				is_read_only=True,
				capability="trace_read",
				risk_level="safe",
				execute=self._tool_trace_status,
			),
			ToolDefinition(
				name="get_trace",
				display_name="读取执行追踪",
				description=TOOL_DESCRIPTIONS["get_trace"],
				parameters={
					"type": "object",
					"properties": {
						"trace_id": {"type": "string", "description": "追踪 ID"},
					},
					"required": ["trace_id"],
				},
				is_read_only=True,
				capability="trace_read",
				risk_level="safe",
				execute=self._tool_get_trace,
			),
			ToolDefinition(
				name="list_traces",
				display_name="列出执行追踪",
				description=TOOL_DESCRIPTIONS["list_traces"],
				parameters={
					"type": "object",
					"properties": {
						"session_id": {"type": "string", "description": "可选会话 ID", "default": ""},
						"limit": {"type": "integer", "description": "返回数量", "default": 20},
					},
				},
				is_read_only=True,
				capability="trace_read",
				risk_level="safe",
				execute=self._tool_list_traces,
			),
		]

	def _state(self, exec_ctx: ExecutionContext) -> dict[str, Any]:
		return exec_ctx.get_plugin_state(
			self.name,
			lambda: {
				"trace_id": "",
				"traceparent": "",
				"sampled": True,
				"active_spans": {},
				"root_span": None,
				"current_llm_span": None,
			},
		)

	async def on_execution_start(self, exec_ctx: ExecutionContext) -> None:
		state = self._state(exec_ctx)
		trace_id = _trace_id(exec_ctx)
		sampled = self._sampler.sampled(trace_id)
		state.update(
			{
				"trace_id": trace_id,
				"traceparent": _traceparent(trace_id),
				"sampled": sampled,
				"active_spans": {},
				"current_llm_span": None,
			}
		)
		root_span = self._new_span(
			exec_ctx=exec_ctx, state=state, spec=SpanSpec(span_type="execution", name="execution", parent_span_id=None)
		)
		state["root_span"] = root_span
		self._sync_metadata(exec_ctx, state)

	async def on_execution_end(self, exec_ctx: ExecutionContext, result: str, error: str) -> None:
		state = self._state(exec_ctx)
		root_span = state.get("root_span")
		if not root_span:
			return
		cancelled = bool(exec_ctx.state.cancelled)
		error_payload = (
			_error_payload(exec_ctx.state.cancel_reason or error or "cancelled", code="execution.cancelled")
			if cancelled
			else (_error_payload(error) if error else {})
		)
		self._finish_pending(exec_ctx, state, error_payload)
		self._finish_span(
			exec_ctx=exec_ctx,
			state=state,
			span=root_span,
			outcome=SpanOutcome(
				success=not error and not cancelled,
				extra={
					"input_tokens": exec_ctx.state.total_input_tokens,
					"output_tokens": exec_ctx.state.total_output_tokens,
					"total_tokens": exec_ctx.state.total_input_tokens + exec_ctx.state.total_output_tokens,
					"round": exec_ctx.state.current_round,
					"status": "cancelled" if cancelled else ("error" if error else "completed"),
				},
				error=error_payload,
			),
		)
		self._sync_metadata(exec_ctx, state)

	def _finish_pending(self, exec_ctx: ExecutionContext, state: dict, error_payload: dict) -> None:
		pending = list(state["active_spans"].values())
		if state["current_llm_span"] is not None:
			pending.append(state["current_llm_span"])
		state["active_spans"].clear()
		state["current_llm_span"] = None
		for span in pending:
			self._finish_span(
				exec_ctx,
				state,
				span,
				outcome=SpanOutcome(
					success=False, error=error_payload or _error_payload("Invocation ended without a result")
				),
			)

	def pre_llm_call(
		self, exec_ctx: ExecutionContext, messages: list[dict], tools: list[dict] | None
	) -> tuple[list[dict], list[dict] | None]:
		state = self._state(exec_ctx)
		span = self._new_span(
			exec_ctx=exec_ctx,
			state=state,
			spec=SpanSpec(
				span_type="llm_call",
				name=f"llm_call_round_{exec_ctx.state.current_round}",
				extra={
					"round": exec_ctx.state.current_round,
					"message_count": len(messages),
					"tool_schema_count": len(tools or []),
				},
			),
		)
		state["current_llm_span"] = span
		return messages, tools

	async def post_llm_call(
		self, exec_ctx: ExecutionContext, messages: list[dict], response: dict, duration_ms: int
	) -> None:
		state = self._state(exec_ctx)
		span = state.get("current_llm_span")
		if not span:
			return
		usage = response.get("usage", {}) if isinstance(response, dict) else {}
		total_usage = response.get("total_usage", {}) if isinstance(response, dict) else {}
		self._finish_span(
			exec_ctx=exec_ctx,
			state=state,
			span=span,
			outcome=SpanOutcome(
				duration_ms=duration_ms,
				extra={
					"input_tokens": usage.get("input_tokens", 0),
					"output_tokens": usage.get("output_tokens", 0),
					"total_input_tokens": total_usage.get("input_tokens", exec_ctx.state.total_input_tokens),
					"total_output_tokens": total_usage.get("output_tokens", exec_ctx.state.total_output_tokens),
				},
			),
		)
		state["current_llm_span"] = None

	async def on_error(self, exec_ctx: ExecutionContext, error: Exception) -> None:
		state = self._state(exec_ctx)
		span = self._new_span(
			exec_ctx=exec_ctx, state=state, spec=SpanSpec(span_type="error", name=error.__class__.__name__)
		)
		self._finish_span(
			exec_ctx=exec_ctx,
			state=state,
			span=span,
			outcome=SpanOutcome(success=False, error=_error_payload(error), force_sample=True),
		)

	async def pre_tool_call(self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict) -> tuple[bool, dict]:
		state = self._state(exec_ctx)
		tool_runtime = _current_tool_runtime(exec_ctx)
		tool_call_id = tool_runtime["tool_call_id"]
		extra = {
			"round": exec_ctx.state.current_round,
			"tool_call_id": tool_call_id,
			"capability": tool_runtime.get("capability", ""),
			"risk_level": tool_runtime.get("risk_level", ""),
			"is_read_only": tool_runtime.get("is_read_only", False),
		}
		if self._include_args:
			extra["arguments"] = self._redaction.redact(arguments)
			extra["argument_keys"] = sorted(arguments.keys())
		else:
			extra["argument_keys"] = sorted(arguments.keys())
		span = self._new_span(
			exec_ctx=exec_ctx, state=state, spec=SpanSpec(span_type="tool_call", name=tool_name, extra=extra)
		)
		state.setdefault("active_spans", {})[tool_call_id] = span
		return True, arguments

	async def post_tool_call(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, result: ToolOutput, duration_ms: int
	) -> ToolOutput:
		state = self._state(exec_ctx)
		tool_runtime = _current_tool_runtime(exec_ctx)
		tool_call_id = tool_runtime["tool_call_id"]
		span = state.setdefault("active_spans", {}).pop(tool_call_id, None)
		result_str = result.context_view()
		success = not result.is_error
		error = _error_payload(result_str, code="tool.output_error") if result.is_error else {}
		extra = {
			"tool_call_id": tool_call_id,
			"risk_level": tool_runtime["risk_level"],
			"content_type": result.content_type,
			"artifact_count": len(result.artifacts),
		}
		if self._include_result:
			extra["result"] = result_str
		if span:
			self._finish_span(
				exec_ctx=exec_ctx,
				state=state,
				span=span,
				outcome=SpanOutcome(
					duration_ms=duration_ms, success=success, extra=extra, error=error, force_sample=not success
				),
			)
		if self._audit_mode and self._kv_store is not None:
			audit_entry = {
				"timestamp": time.time(),
				"tool_name": tool_name,
				"tool_call_id": tool_call_id,
				"arguments": self._redaction.redact(arguments),
				"result": result_str,
				"duration_ms": duration_ms,
				"session_id": exec_ctx.state.metadata.get("session_id", ""),
				"trace_id": state["trace_id"],
			}
			self._schedule(self._kv_store.set_value(f"audit:{uuid.uuid4().hex}", audit_entry))
		return result

	async def on_tool_call_failed(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, error: dict, duration_ms: int
	) -> None:
		state = self._state(exec_ctx)
		tool_runtime = _current_tool_runtime(exec_ctx)
		tool_call_id = tool_runtime["tool_call_id"]
		span = state.setdefault("active_spans", {}).pop(tool_call_id, None)
		if span:
			self._finish_span(
				exec_ctx=exec_ctx,
				state=state,
				span=span,
				outcome=SpanOutcome(
					duration_ms=duration_ms,
					success=False,
					extra={"tool_call_id": tool_call_id, "risk_level": tool_runtime["risk_level"]},
					error=error,
					force_sample=True,
				),
			)

	async def on_round_end(
		self, exec_ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		state = self._state(exec_ctx)
		span = self._new_span(
			exec_ctx=exec_ctx,
			state=state,
			spec=SpanSpec(
				span_type="round_end",
				name=f"round_{exec_ctx.state.current_round}",
				extra={
					"round": exec_ctx.state.current_round,
					"input_tokens": exec_ctx.state.total_input_tokens,
					"output_tokens": exec_ctx.state.total_output_tokens,
					"tool_count": len(tool_calls),
				},
			),
		)
		self._finish_span(exec_ctx=exec_ctx, state=state, span=span, outcome=SpanOutcome(duration_ms=0))

	async def close(self) -> None:
		try:
			await asyncio.shield(asyncio.gather(*tuple(self._pending_tasks), return_exceptions=True))
		finally:
			# Report observed failures without losing unfinished exports. 传播已观测错误，保留未完成导出的归属。
			errors, self._task_errors = self._task_errors, []
			if len(errors) == 1 and not isinstance(errors[0], asyncio.CancelledError):
				raise errors[0]
			if errors:
				raise BaseExceptionGroup("tracing background tasks failed", errors)

	async def _tool_trace_status(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		return ToolOutput.json_output(
			{
				"enabled": True,
				"output": self._output,
				"has_span_store": self._span_store is not None,
				"has_callback": self._callback is not None,
				"has_exporter": self._exporter is not None,
				"sample_rate": self._sample_rate,
				"sample_errors": self._sample_errors,
				"slow_span_ms": self._slow_span_ms,
				"recent_limit": self._recent_limit,
				"queue_limit": self._queue_limit,
				"pending": len(self._pending_tasks),
				"stats": dict(self._stats),
			},
			summary=f"tracing emitted={self._stats['emitted']} stored={self._stats['stored']}",
		)

	async def _tool_get_trace(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		trace_id = str(args.get("trace_id", ""))
		if not trace_id:
			return ToolOutput.error("trace_id 不能为空")
		spans = []
		if self._span_store is not None:
			spans = await self._span_store.query_by_trace(trace_id)
		if not spans:
			spans = [span for span in self._recent_spans if span.get("trace_id") == trace_id]
		spans = sorted(spans, key=lambda item: (item.get("start_time", 0), item.get("span_id", "")))
		return ToolOutput.json_output(
			{
				"trace_id": trace_id,
				"spans": spans,
				"count": len(spans),
				"summary": _trace_summary(spans),
			},
			summary=f"trace {trace_id}: {len(spans)} spans",
			llm_view=_trace_llm_view(trace_id, spans),
		)

	async def _tool_list_traces(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		limit = bounded_int(args.get("limit", 20), 1, 200)
		session_id = str(args.get("session_id", ""))
		by_trace: dict[str, dict[str, Any]] = {}
		for span in list(self._recent_spans):
			if session_id and span.get("session_id") != session_id:
				continue
			trace_id = span.get("trace_id", "")
			item = by_trace.setdefault(
				trace_id,
				{
					"trace_id": trace_id,
					"session_id": span.get("session_id", ""),
					"agent_name": span.get("agent_name", ""),
					"span_count": 0,
					"errors": 0,
					"start_time": span.get("start_time", 0),
					"last_time": span.get("end_time", span.get("start_time", 0)),
				},
			)
			item["span_count"] += 1
			item["errors"] += 1 if span.get("error") else 0
			item["start_time"] = min(item["start_time"], span.get("start_time", item["start_time"]))
			item["last_time"] = max(item["last_time"], span.get("end_time", span.get("start_time", item["last_time"])))
		traces = sorted(by_trace.values(), key=lambda item: item["last_time"], reverse=True)[:limit]
		return ToolOutput.json_output(
			{"traces": traces, "count": len(traces)},
			summary=f"找到 {len(traces)} 条 trace",
			llm_view=_trace_list_llm_view(traces),
		)

	def _new_span(self, exec_ctx: ExecutionContext, state: dict[str, Any], *, spec: SpanSpec) -> dict[str, Any]:
		return self._span_factory.new_span(
			exec_ctx=exec_ctx,
			state=state,
			spec=spec,
		)

	def _finish_span(
		self,
		exec_ctx: ExecutionContext,
		state: dict[str, Any],
		span: dict[str, Any],
		*,
		outcome: SpanOutcome | None = None,
	) -> None:
		outcome = outcome if outcome is not None else SpanOutcome()
		end_time = time.time()
		span["end_time"] = end_time
		span["duration_ms"] = int(
			outcome.duration_ms if outcome.duration_ms is not None else (end_time - span["start_time"]) * 1000
		)
		span["success"] = outcome.success
		if outcome.extra:
			span.update(outcome.extra)
		if outcome.error:
			span["error"] = outcome.error
		self._emit(span, force_sample=outcome.force_sample or bool(outcome.error))
		self._sync_metadata(exec_ctx, state)

	def _emit(self, span: dict[str, Any], force_sample: bool = False) -> None:
		self._span_emitter.emit(span, force_sample)

	def _should_emit(self, span: dict[str, Any], force_sample: bool) -> bool:
		return self._sampler.should_emit(span, force_sample)

	async def _save_span(self, span: dict[str, Any]) -> None:
		assert self._span_store is not None
		await self._span_store.save_span(dict(span))
		self._stats["stored"] += 1

	def _schedule(self, coro: Any) -> None:
		if len(self._pending_tasks) >= self._queue_limit:
			self._stats["dropped"] += 1
			if hasattr(coro, "close"):
				coro.close()
			raise RuntimeError("tracing async export queue is full")
		try:
			loop = asyncio.get_running_loop()
			task = loop.create_task(coro)
		except RuntimeError:
			self._stats["dropped"] += 1
			if hasattr(coro, "close"):
				coro.close()
			raise RuntimeError("tracing async output requires a running event loop")
		self._pending_tasks.add(task)
		task.add_done_callback(self._on_task_done)

	def _on_task_done(self, task: asyncio.Task) -> None:
		self._pending_tasks.discard(task)
		try:
			exc = task.exception()
		except asyncio.CancelledError as cancelled:
			exc = cancelled
		if exc is not None:
			self._stats["failed"] += 1
			self._task_errors.append(exc)

	def _sync_metadata(self, exec_ctx: ExecutionContext, state: dict[str, Any]) -> None:
		exec_ctx.state.metadata["tracing"] = {
			"trace_id": state.get("trace_id", ""),
			"traceparent": state.get("traceparent", ""),
			"sampled": bool(state.get("sampled", True)),
			"emitted": self._stats["emitted"],
			"dropped": self._stats["dropped"],
		}


def _current_tool_runtime(exec_ctx: ExecutionContext) -> dict[str, Any]:
	return exec_ctx.runtime.plugin_states["_tool_runtime_contexts"][id(asyncio.current_task())]


def _span_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
	"""Convert execution metadata into JSON-safe span values. 将执行元数据转换为可持久化的追踪值。"""
	return {key: _span_metadata_value(value) for key, value in metadata.items()}


def _span_metadata_value(value: Any) -> Any:
	if isinstance(value, (str, int, float, bool)) or value is None:
		return value
	if isinstance(value, list):
		return [_span_metadata_value(item) for item in value]
	if isinstance(value, tuple):
		return [_span_metadata_value(item) for item in value]
	if isinstance(value, dict):
		return {str(key): _span_metadata_value(item) for key, item in value.items()}
	return str(value)


def _trace_id(exec_ctx: ExecutionContext) -> str:
	metadata = exec_ctx.state.metadata
	existing = str(metadata.get("trace_id") or metadata.get("run_id") or "")
	if existing:
		return hashlib.sha256(existing.encode("utf-8")).hexdigest()[:32]
	return uuid.uuid4().hex


def _traceparent(trace_id: str) -> str:
	trace_id = (trace_id or uuid.uuid4().hex)[:32].ljust(32, "0")
	return f"00-{trace_id}-{uuid.uuid4().hex[:16]}-01"


def _sampled(trace_id: str, sample_rate: float) -> bool:
	if sample_rate >= 1.0:
		return True
	if sample_rate <= 0.0:
		return False
	value = int(hashlib.sha256(trace_id.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
	return value <= sample_rate


def _redact(value: Any, redact_keys: set[str], stats: dict[str, int]) -> Any:
	if isinstance(value, dict):
		redacted = {}
		for key, item in value.items():
			if str(key).lower() in redact_keys:
				redacted[key] = "[REDACTED]"
				stats["redacted"] += 1
			else:
				redacted[key] = _redact(item, redact_keys, stats)
		return redacted
	if isinstance(value, list):
		return [_redact(item, redact_keys, stats) for item in value]
	if isinstance(value, str):
		return value
	return value


def _error_payload(error: Any, code: str = "trace.error") -> dict[str, Any]:
	if isinstance(error, ErrorEnvelope):
		return error.to_dict()
	if isinstance(error, Exception):
		return ErrorEnvelope(
			code=code,
			message=str(error),
			category=ErrorCategory.INTERNAL,
			retryable=False,
			details={"class": error.__class__.__name__},
		).to_dict()
	return ErrorEnvelope(
		code=code,
		message=str(error),
		category=ErrorCategory.TOOL,
		retryable=False,
	).to_dict()


def _trace_summary(spans: list[dict[str, Any]]) -> dict[str, Any]:
	return {
		"span_count": len(spans),
		"errors": sum(1 for span in spans if span.get("error")),
		"tool_calls": sum(1 for span in spans if span.get("type") == "tool_call"),
		"llm_calls": sum(1 for span in spans if span.get("type") == "llm_call"),
		"duration_ms": max([span.get("duration_ms", 0) for span in spans], default=0),
	}


def _trace_llm_view(trace_id: str, spans: list[dict[str, Any]]) -> str:
	lines = [f"Trace {trace_id}", f"Spans: {len(spans)}"]
	if not spans:
		lines.append("（无 span）")
		return "\n".join(lines)
	for index, span in enumerate(spans, start=1):
		lines.append(
			f"{index}. {span.get('span_id', '')} {span.get('type', '')}:{span.get('name', '')} "
			f"status={span.get('status', '')} success={span.get('success', '')} duration_ms={span.get('duration_ms', '')}"
		)
		parent = span.get("parent_span_id")
		if parent:
			lines.append(f"   parent_span_id: {parent}")
		if span.get("error"):
			lines.append(f"   error: {span['error']}")
	return "\n".join(lines)


def _trace_list_llm_view(traces: list[dict[str, Any]]) -> str:
	lines = [f"list_traces（{len(traces)} 项）"]
	if not traces:
		lines.append("（无 trace）")
		return "\n".join(lines)
	for index, trace in enumerate(traces, start=1):
		lines.append(
			f"{index}. trace_id={trace.get('trace_id', '')} session_id={trace.get('session_id', '')} "
			f"agent={trace.get('agent_name', '')} spans={trace.get('span_count', 0)} errors={trace.get('errors', 0)} "
			f"start_time={trace.get('start_time', '')} last_time={trace.get('last_time', '')}"
		)
	return "\n".join(lines)


def _strict_float(value: Any, minimum: float, maximum: float, field_name: str) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise ConfigError(f"{field_name} must be a number")
	if not minimum <= value <= maximum:
		raise ValueError(f"{field_name} must be between {minimum} and {maximum}")
	return value


def _log_span(span: dict[str, Any]) -> None:
	span_type = span.get("type", "unknown")
	duration = span.get("duration_ms", 0)
	trace_id = span.get("trace_id", "")
	if span_type == "tool_call":
		success = "ok" if span.get("success") else "error"
		logger.info(
			"[trace] %s tool=%s duration=%sms round=%s trace=%s",
			success,
			span.get("name", ""),
			duration,
			span.get("round", 0),
			trace_id,
		)
	elif span_type == "round_end":
		logger.info(
			"[trace] round=%s tokens=%s+%s tools=%s trace=%s",
			span.get("round", 0),
			span.get("input_tokens", 0),
			span.get("output_tokens", 0),
			span.get("tool_count", 0),
			trace_id,
		)
	elif span_type == "llm_call":
		logger.info("[trace] llm_call duration=%sms round=%s trace=%s", duration, span.get("round", 0), trace_id)
	elif span_type == "execution":
		success = "ok" if span.get("success") else "error"
		logger.info(
			"[trace] %s execution duration=%sms tokens=%s+%s trace=%s",
			success,
			duration,
			span.get("input_tokens", 0),
			span.get("output_tokens", 0),
			trace_id,
		)
	elif span_type == "error":
		logger.info("[trace] error name=%s trace=%s", span.get("name", ""), trace_id)
