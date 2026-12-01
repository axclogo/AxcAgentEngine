"""Explicit resources for discussion examples; no engineering acceptance claim. 讨论示例显式资源，不代表工程交付验收。"""

from collections.abc import Callable

from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
from axc_agent_engine.adapters.storage.task_artifacts import InMemoryTaskArtifactStore
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.plugins.agent_runtime.host import AgentHost
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.task_runtime.models import (
	AcceptanceCheck,
	RequirementRef,
	RequirementRevision,
	TaskContract,
	TaskSubmission,
	VerificationRecord,
)
from axc_agent_engine.plugins.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.task_runtime.verification import VerificationInput, VerifierRegistry, result_hash
from axc_agent_engine.sidecar.multi_agent import SessionTurn
from axc_agent_engine.sidecar.multi_agent.scheduler.supervisor import SupervisorCommand


async def verify_discussion(request: VerificationInput) -> VerificationRecord:
	result = request.record.attempts[-1].result
	if result is None:
		raise ValueError("Missing turn result")
	passed = isinstance(result.output, dict) or (isinstance(result.output, str) and bool(result.output.strip()))
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=passed,
		detail="Discussion format check only; this does not validate an engineering deliverable.",
	)


async def discussion_host(
	registry: PluginRegistry, topic: str, supervisor: str = ""
) -> tuple[AgentHost, Callable[[SessionTurn], TaskSubmission]]:
	verifiers = VerifierRegistry()
	verifiers.register(
		"discussion_format",
		verify_discussion,
		description="Check discussion response format only; this does not verify engineering delivery",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	engine = create_agent_host(
		plugin_registry=registry,
		runtime_plugins=(
			task_runtime_plugin(
				TaskResources("discussion", InMemoryTaskStore(), InMemoryTaskArtifactStore(), verifiers)
			),
		),
	)
	await engine.capabilities.require(TASKS).requirements.create(
		RequirementRevision(
			scope_id="discussion",
			requirement_id="topic",
			revision=1,
			source_text=topic,
		)
	)

	def contract_factory(turn: SessionTurn) -> TaskSubmission:
		task_id = f"{turn.session_id}-{turn.index}"
		schema = (
			SupervisorCommand.model_json_schema()
			if turn.agent_name == supervisor
			else {"type": "string", "minLength": 1}
		)
		contract = TaskContract(
			scope_id="discussion",
			task_id=task_id,
			agent_name=turn.agent_name,
			objective=turn.prompt,
			requirements=(RequirementRef(requirement_id="topic", revision=1),),
			output_schema=schema,
			checks=(AcceptanceCheck(check_id="turn", verifier_id="discussion_format", requirement_ids=("topic",)),),
		)
		return TaskSubmission(contract=contract, idempotency_key=task_id)

	return engine, contract_factory
