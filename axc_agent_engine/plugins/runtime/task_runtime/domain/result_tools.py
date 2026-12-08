"""Attempt-bound kernel tools; never shared between model runs. 尝试级内核工具，不跨运行共享。"""

from collections.abc import Callable
from typing import Any, TypeVar

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.submissions import (
	ReplacementProposal,
	count_submission,
	replace_branch,
	stage_result,
)
from axc_agent_engine.plugins.runtime.task_runtime.errors import CorrectableTaskError, InvalidTaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import AttemptRecord, CandidateOutput, TaskResult
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction
from axc_agent_engine.plugins.runtime.task_runtime.schema import candidate_schema, canonical_json

T = TypeVar("T")


class ResultTools:
	def __init__(self, binding: TaskBinding) -> None:
		self.binding = binding

	async def _transact(self, operation: Callable[[TaskTransaction], T]) -> T:
		self.binding.service.check_scope(self.binding.lease)
		return await self.binding.service.store.transact(self.binding.lease.scope_id, operation)

	async def count(self, args: dict[str, Any]) -> None:
		await self._transact(lambda tx: count_submission(tx, self.binding.lease))

	async def submit(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		try:
			candidate = CandidateOutput.model_validate_json(canonical_json(args))
		except InvalidTaskError as exc:
			raise CorrectableTaskError(str(exc)) from exc
		result = TaskResult(
			task_id=self.binding.lease.task_id,
			attempt_id=self.binding.lease.attempt_id,
			contract_hash=self.binding.contract.digest,
			**candidate.model_dump(exclude={"protocol_version"}),
		)
		if result.artifacts and self.binding.artifacts is None:
			raise RuntimeError("Result artifacts require the injected TaskArtifactStore")
		if self.binding.artifacts is not None:
			for ref in result.artifacts:
				await self.binding.artifacts.read(ref)
		await self._transact(lambda tx: stage_result(tx, self.binding.lease, result))
		return ToolOutput.json_output({"submitted": True, "acceptance": "pending independent verification"})

	async def replace(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		proposal = ReplacementProposal.model_validate_json(canonical_json(args))
		record = await self._transact(lambda tx: replace_branch(tx, self.binding.lease, proposal))
		data = record.model_dump(mode="json")
		return ToolOutput(
			content=data, content_type="json", context_records={f"replacement:{record.failed_task_id}": data}
		)

	def tools(self) -> list[ToolDefinition]:
		submit = ToolDeclaration(
			"submit_task_result",
			"提交任务结果",
			"Submit task result",
			description="Submit the final candidate for independent acceptance. This is the only result channel. "
			"Use the exact candidate schema; output must meet the contract. Fix tool errors and resubmit within "
			"policy.max_result_submissions. Success ends this attempt, but does not mean acceptance. "
			"Wait for children and explicitly replace failed branches before submitting.",
			parameters=candidate_schema(self.binding.contract.output_schema),
			invocation="agent",
			availability=None,
		)
		replace_failed = ToolDeclaration(
			"replace_failed_task",
			"处置失败分支",
			"Replace failed task",
			description="Record an immutable replacement of a failed or cancelled child by an independently "
			"accepted child of this attempt covering all its requirement revisions. Give a reason. "
			"Do not use for blocked or unknown writes: those require evidence-based reconcile_task "
			"or host reconciliation. Returns the disposition.",
			parameters=ReplacementProposal.model_json_schema(),
			invocation="agent",
			availability=None,
		)
		return [
			ToolDefinition.from_declaration(
				submit,
				ToolExecution(
					execute=self.submit,
					on_call=self.count,
					ends_run=True,
					tracks_effects=False,
					is_read_only=False,
				),
			),
			ToolDefinition.from_declaration(
				replace_failed,
				ToolExecution(execute=self.replace, tracks_effects=False, is_read_only=False),
			),
		]


def task_registry(registry: ToolRegistryPort) -> ToolRegistryPort:
	binding = current_binding()
	if binding is not None and binding.reconciliation_run_id:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_tool import reconciliation_tool

		return registry.read_only_overlay(reconciliation_tool(root=True))
	return registry.for_run(ResultTools(binding).tools()) if binding is not None else registry


async def submission_state() -> AttemptRecord | None:
	binding = current_binding()
	if binding is None or binding.reconciliation_run_id:
		return None
	record = await binding.service.get(binding.lease.task_id)
	attempt = record.attempts[-1]
	if attempt.attempt_id != binding.lease.attempt_id:
		await binding.guard()
	return attempt


async def reconciliation_finished() -> bool:
	binding = current_binding()
	if binding is None or not binding.reconciliation_run_id:
		return False
	record = await binding.service.get(binding.lease.task_id)
	return record.reconciliation_runs[-1].status == "completed"
