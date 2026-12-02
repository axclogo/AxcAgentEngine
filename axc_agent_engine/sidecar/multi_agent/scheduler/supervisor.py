"""Supervisor dispatch requires an explicit structured command. 主管指派必须提供明确的结构化命令。"""

from typing import TYPE_CHECKING, Literal, Self

from pydantic import model_validator

from axc_agent_engine.plugins.runtime.task_runtime.models import Identifier, NonemptyText, ProtocolRecord

if TYPE_CHECKING:
	from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
	from axc_agent_engine.sidecar.multi_agent.shared_context import SharedContext


class SupervisorCommand(ProtocolRecord):
	action: Literal["assign", "stop"]
	agent_name: Identifier | None = None
	objective: NonemptyText | None = None

	@model_validator(mode="after")
	def validate_assignment(self) -> Self:
		if self.action == "assign" and (self.agent_name is None or self.objective is None):
			raise ValueError("Assignment requires agent_name and objective")
		if self.action == "stop" and (self.agent_name is not None or self.objective is not None):
			raise ValueError("Stop cannot contain an assignment")
		return self


class SupervisorScheduler:
	def __init__(self, supervisor: "Agent", workers: list["Agent"]) -> None:
		if supervisor is None or not workers:
			raise ValueError("Supervisor scheduling requires a supervisor and workers")
		self._supervisor = supervisor
		self._workers = {worker.name: worker for worker in workers}
		if len(self._workers) != len(workers):
			raise ValueError("Worker names must be unique")

	def steps_per_round(self, agents: list) -> int:
		return 2

	def select_speakers(self, ctx: "SharedContext", agents: list, step: int) -> list:
		if step % 2 == 0:
			return [self._supervisor]
		last = ctx.get_last_message()
		if last is None or last["agent"] != self._supervisor.name:
			raise ValueError("Missing supervisor assignment")
		command = SupervisorCommand.model_validate_json(last["content"])
		if command.action == "stop":
			return []
		if command.agent_name not in self._workers:
			raise ValueError(f"Unknown assigned worker: {command.agent_name}")
		return [self._workers[command.agent_name]]
