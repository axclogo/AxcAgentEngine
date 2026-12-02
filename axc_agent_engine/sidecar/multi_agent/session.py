"""Multi-agent sessions execute every turn through task contracts. 多 Agent 会话的每次发言均通过任务契约执行。"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskStatus, TaskSubmission
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json
from axc_agent_engine.sidecar.multi_agent.events import MultiAgentEvent
from axc_agent_engine.sidecar.multi_agent.modes import (
	ModeRuntime,
	build_scheduler_for_mode,
	build_stop_condition_for_mode,
	mode_prompt_guidance,
)
from axc_agent_engine.sidecar.multi_agent.persona import build_persona_prompt
from axc_agent_engine.sidecar.multi_agent.shared_context import SharedContext
from axc_agent_engine.sidecar.multi_agent.types import MultiAgentEventType, SessionMode

if TYPE_CHECKING:
	from axc_agent_engine.host import Agent
	from axc_agent_engine.sidecar.multi_agent.scheduler import Scheduler
	from axc_agent_engine.sidecar.multi_agent.stop_condition import StopCondition

E = MultiAgentEventType


@dataclass(frozen=True)
class SessionTurn:
	session_id: str
	agent_name: str
	prompt: str
	index: int


@dataclass(frozen=True)
class SessionConfig:
	mode: SessionMode = SessionMode.GROUP_CHAT
	topic: str = ""
	max_rounds: int = 10
	supervisor: Agent | None = None
	persona: dict[str, dict] = field(default_factory=dict)
	scheduler: Scheduler | None = None
	stop_condition: StopCondition | None = None
	utility_model: LLMProvider | None = None


class MultiAgentEventSink:
	"""Builds public multi-agent events and non-stream result text.
	构建公开多 Agent 事件和非流式结果文本。"""

	def round_start(self, round_num: int) -> MultiAgentEvent:
		return MultiAgentEvent(type=E.ROUND_START, round_num=round_num)

	def round_end(self, round_num: int) -> MultiAgentEvent:
		return MultiAgentEvent(type=E.ROUND_END, round_num=round_num)

	def done(self, content: str, round_num: int, metadata: dict | None = None) -> MultiAgentEvent:
		return MultiAgentEvent(type=E.DONE, content=content, round_num=round_num, metadata=deepcopy(metadata or {}))

	def message(self, agent_name: str, content: str, round_num: int) -> MultiAgentEvent:
		return MultiAgentEvent(type=E.MESSAGE, agent_name=agent_name, content=content, round_num=round_num)


class SocialFeedBuilder:
	"""Maintains the social-mode feed artifact from round messages.
	根据轮次消息维护 social 模式 feed artifact。"""

	def update(self, shared: SharedContext, round_num: int) -> None:
		if "feed" not in shared.artifacts:
			shared.artifacts["feed"] = []
		feed = shared.artifacts["feed"]
		round_msgs = [m for m in shared.messages if m["round"] == round_num]
		for msg in round_msgs:
			if msg["agent"] == "__system__":
				continue
			action = json.loads(msg["content"])
			if not isinstance(action, dict):
				raise TypeError("Social feed actions must be JSON objects")
			feed.append({**action, "agent": msg["agent"], "round": round_num})


class MultiAgentSession:
	"""The host supplies acceptance contracts for every turn. 宿主为每次发言提供验收契约。"""

	def __init__(
		self,
		agents: list[Agent],
		runtime: TaskRuntime,
		contract_factory: Callable[[SessionTurn], TaskSubmission],
		config: SessionConfig | None = None,
	) -> None:
		settings = config or SessionConfig()
		if settings.max_rounds < 1 or not callable(contract_factory):
			raise ValueError("Session requires positive rounds and a contract factory")
		self._agents = agents
		self._runtime = runtime
		self._contract_factory = contract_factory
		self._mode = settings.mode
		self._max_rounds = settings.max_rounds
		self._supervisor = settings.supervisor
		self._persona = settings.persona
		self._utility_model = settings.utility_model
		self._scheduler = self._default_scheduler() if settings.scheduler is None else settings.scheduler
		self._stop_condition = (
			self._default_stop_condition() if settings.stop_condition is None else settings.stop_condition
		)
		self._shared = SharedContext(topic=settings.topic)
		self._session_id = uuid.uuid4().hex
		self._stopped = False
		self._total_speaks = 0
		self._agent_speaks: dict[str, int] = {}
		self._events = MultiAgentEventSink()
		self._social_feed = SocialFeedBuilder()

	def stop(self) -> None:
		self._stopped = True

	async def run(self) -> str:
		parts = [f"[{event.agent_name}] {event.content}" async for event in self.stream() if event.type == E.MESSAGE]
		return "\n\n".join(parts)

	async def stream(self) -> AsyncIterator[MultiAgentEvent]:
		all_agents = self._get_all_agents()
		steps = self._scheduler.steps_per_round(all_agents)
		if steps < 1:
			raise ValueError("Session scheduler requires a positive round size")
		for round_num in range(self._max_rounds):
			yield self._events.round_start(round_num)
			stop, reason = (
				(True, "手动停止") if self._stopped else await self._stop_condition.should_stop(self._shared, round_num)
			)
			if stop:
				yield self._events.done(reason or "手动停止", round_num, self._build_stats())
				return
			for offset in range(steps):
				speakers = self._scheduler.select_speakers(self._shared, all_agents, round_num * steps + offset)
				if not speakers:
					yield self._events.done("无可用发言者", round_num, self._build_stats())
					return
				for agent in speakers:
					if self._stopped:
						yield self._events.done("手动停止", round_num, self._build_stats())
						return
					yield await self._execute_turn(agent, round_num)
			if self._mode == SessionMode.SOCIAL:
				self._social_feed.update(self._shared, round_num)
			yield self._events.round_end(round_num)
		yield self._events.done("轮次上限", self._max_rounds, self._build_stats())

	async def _execute_turn(self, agent: Agent, round_num: int) -> MultiAgentEvent:
		turn = SessionTurn(self._session_id, agent.name, self._build_prompt(agent), self._total_speaks)
		submission = self._contract_factory(turn)
		if submission.contract.agent_name != agent.name:
			raise TaskError(TaskErrorCode.FORBIDDEN, "Turn contract changed the selected agent")
		await self._runtime.submit_task(submission.contract, submission.idempotency_key)
		record = await self._runtime.execute_task(submission.contract.task_id)
		if record.status != TaskStatus.ACCEPTED:
			raise TaskError(
				TaskErrorCode.VERIFICATION_REJECTED, f"Turn task {record.contract.task_id}: {record.status}"
			)
		result = record.attempts[-1].result
		if result is None:
			raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Accepted turn has no result")
		content = result.output if isinstance(result.output, str) else canonical_json(result.output)
		self._record_speak(agent.name)
		self._shared.add_message(agent.name, content, round_num)
		return self._events.message(agent.name, content, round_num)

	def _build_prompt(self, agent: Any) -> str:
		"""Build a speaker prompt from shared context and persona.
		基于共享上下文和角色设定构建 Agent prompt。"""
		parts: list[str] = [f"讨论主题：{self._shared.topic}"]
		if agent.name in self._persona:
			persona_text = build_persona_prompt(self._persona[agent.name])
			if persona_text:
				parts.append(persona_text)
		guidance = mode_prompt_guidance(self._mode) if self._mode != SessionMode.CUSTOM else ""
		if guidance:
			parts.append(f"模式要求：{guidance}")
		history = self._shared.get_history(exclude_agent=agent.name, limit=10)
		for msg in history:
			parts.append(f"[{msg['agent']}] {msg['content']}")
		if self._mode == SessionMode.SOCIAL and "feed" in self._shared.artifacts:
			feed = self._shared.artifacts["feed"]
			if feed:
				parts.append("--- 信息流 ---")
				parts.extend(json.dumps(item, ensure_ascii=False) for item in feed[-5:])
		last = self._shared.get_last_message(exclude_agent=agent.name)
		if last:
			parts.append(f"请回应 [{last['agent']}] 的发言，给出你的观点。")
		else:
			parts.append("请就主题发表你的观点。")
		return "\n".join(parts)

	def _record_speak(self, agent_name: str) -> None:
		self._total_speaks += 1
		self._agent_speaks[agent_name] = self._agent_speaks.get(agent_name, 0) + 1

	def _build_stats(self) -> dict:
		return {"total_speaks": self._total_speaks, "agent_speaks": dict(self._agent_speaks)}

	def _get_all_agents(self) -> list:
		agents = list(self._agents)
		if self._supervisor and self._supervisor not in agents:
			agents.insert(0, self._supervisor)
		return agents

	def _default_scheduler(self) -> Any:
		return build_scheduler_for_mode(self._mode, self._mode_runtime())

	def _default_stop_condition(self) -> Any:
		return build_stop_condition_for_mode(self._mode, self._mode_runtime())

	def _mode_runtime(self) -> ModeRuntime:
		return ModeRuntime(
			agents=self._agents,
			supervisor=self._supervisor,
			persona=self._persona,
			max_rounds=self._max_rounds,
			utility_model=self._utility_model,
		)
