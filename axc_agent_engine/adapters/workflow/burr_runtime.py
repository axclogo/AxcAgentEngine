"""Track workflow transitions through optional Burr actions. 通过可选的 Burr 动作记录工作流状态转移。"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.workflow import WorkflowResumePlan, WorkflowResumeRequest, WorkflowStatus
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import (
	MemoryWorkflowRuntime,
	WorkflowRecord,
)

_BURR_TELEMETRY_LOCK = threading.RLock()


@contextmanager
def _burr_telemetry(enabled: bool) -> Iterator[None]:
	"""Scope Burr's process flag to synchronous adapter calls. 将 Burr 进程级开关限于适配器同步调用。"""
	with _BURR_TELEMETRY_LOCK:
		from burr import telemetry

		previous = telemetry.g_telemetry_enabled
		try:
			if enabled:
				# Burr exposes disable_telemetry only; enabling needs its flag. Burr 只有关闭 API，开启需设置现有标志。
				telemetry.g_telemetry_enabled = True
			else:
				telemetry.disable_telemetry()
			yield
		finally:
			telemetry.g_telemetry_enabled = previous


class BurrWorkflowRuntime(MemoryWorkflowRuntime):
	"""Record workflow transitions with Burr. 使用 Burr 记录工作流状态转移。"""

	def __init__(self, *, telemetry_enabled: bool = False) -> None:
		if not isinstance(telemetry_enabled, bool):
			raise InvalidArgumentError("telemetry_enabled must be a bool")
		super().__init__()
		self._telemetry_enabled = telemetry_enabled
		self._burr = self._load_burr()

	def _start_resume(self, request: WorkflowResumeRequest, plan: WorkflowResumePlan) -> None:
		metadata = {**request.metadata, **plan.metadata, "message": request.message, "kind": plan.kind}
		self._set_state(request.run_id, WorkflowStatus.RUNNING, metadata)
		self._run_burr_action("resume", request.run_id, metadata)

	def _set_state(self, run_id: str, status: WorkflowStatus, values: dict[str, Any] | None = None) -> None:
		with _burr_telemetry(self._telemetry_enabled):
			State = self._burr["State"]
			state = State(values or {}).update(status=status.value)
			self._records[run_id] = WorkflowRecord(status=status, state=dict(state.get_all()))

	def _run_burr_action(self, action_name: str, run_id: str, values: dict[str, Any]) -> None:
		with _burr_telemetry(self._telemetry_enabled):
			from burr.core import State

			ApplicationBuilder = self._burr["ApplicationBuilder"]
			action = self._burr["action"]

			@action(reads=[], writes=["action_name", "run_id"])
			def workflow_action(state: State) -> State:
				return state.update(action_name=action_name, run_id=run_id)

			app = (
				ApplicationBuilder()
				.with_state(**values)
				.with_actions(workflow_action)
				.with_entrypoint("workflow_action")
				.build()
			)
			_, _, state = app.run(halt_after=["workflow_action"])
			self._records[run_id] = WorkflowRecord(
				status=self._records[run_id].status,
				state=dict(state.get_all()),
			)

	def _load_burr(self) -> dict[str, Any]:
		try:
			with _burr_telemetry(self._telemetry_enabled):
				from burr.core import ApplicationBuilder, State, action
		except ImportError as e:
			raise RuntimeError("BurrWorkflowRuntime requires installing axc-agent-engine[workflow]") from e
		return {
			"ApplicationBuilder": ApplicationBuilder,
			"State": State,
			"action": action,
		}
