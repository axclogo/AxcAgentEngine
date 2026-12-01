"""Offline durable protocol example with an independently checked result. 使用独立结果验收的离线持久协议示例。"""

import asyncio
import tempfile
from pathlib import Path

from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.adapters.storage.task_artifacts import FileTaskArtifactStore
from axc_agent_engine.plugins.task_runtime.domain.execution import TaskExecution
from axc_agent_engine.plugins.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.task_runtime.models import (
	AcceptanceCheck,
	RequirementRef,
	RequirementRevision,
	TaskContract,
	TaskResult,
	VerificationRecord,
)
from axc_agent_engine.plugins.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.task_runtime.verification import VerificationInput, VerifierRegistry, result_hash


class ArithmeticExecutor:
	def require_agent(self, agent_name: str) -> None:
		if agent_name != "arithmetic":
			raise ValueError(f"Unknown agent: {agent_name}")

	async def execute(self, execution: TaskExecution) -> TaskResult:
		return TaskResult(
			task_id=execution.lease.task_id,
			attempt_id=execution.lease.attempt_id,
			contract_hash=execution.record.contract.digest,
			output={"sum": 2 + 3},
			completed_requirements=("sum",),
		)


async def verify_sum(request: VerificationInput) -> VerificationRecord:
	result = request.record.attempts[-1].result
	if result is None:
		raise ValueError("Candidate is missing")
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=result.output == {"sum": 5},
		detail="Independent expected-value comparison: 2 + 3 = 5",
	)


async def main() -> None:
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory)
		store = SQLiteTaskStore(root / "tasks.sqlite")
		await store.initialize()
		verifiers = VerifierRegistry()
		verifiers.register(
			"sum_verifier",
			verify_sum,
			description="Compare the arithmetic result with the exact expected sum",
			rule_schema={"type": "object", "additionalProperties": False},
		)
		runtime = TaskRuntime(
			TaskResources("demo", store, FileTaskArtifactStore(root), verifiers), ArithmeticExecutor()
		)
		await runtime.requirements.create(
			RequirementRevision(
				scope_id="demo",
				requirement_id="sum",
				revision=1,
				source_text="输入 2 和 3 必须得到 5。",
			)
		)
		contract = TaskContract(
			scope_id="demo",
			task_id="sum-task",
			agent_name="arithmetic",
			objective="计算并提交 sum",
			requirements=(RequirementRef(requirement_id="sum", revision=1),),
			output_schema={
				"type": "object",
				"properties": {"sum": {"type": "integer"}},
				"required": ["sum"],
				"additionalProperties": False,
			},
			checks=(AcceptanceCheck(check_id="sum-check", verifier_id="sum_verifier", requirement_ids=("sum",)),),
		)
		await runtime.submit(contract, "logical-request-1")
		result = await runtime.execute("sum-task")
		print(result.model_dump_json(indent=2))
		await runtime.close()


if __name__ == "__main__":
	asyncio.run(main())
