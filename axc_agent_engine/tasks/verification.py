"""Acceptance records bind checks to exact candidate content. 验收记录绑定规则和确定候选内容。"""

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass

from axc_agent_engine.tasks.contracts import (
	AcceptanceCheck,
	RequirementRevision,
	SettlementStatus,
	TaskLease,
	TaskRecord,
	TaskResult,
	TaskStatus,
	VerificationRecord,
)
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode
from axc_agent_engine.tasks.ownership import check_ancestors, owned_task, replace_attempt
from axc_agent_engine.tasks.ports import TaskArtifactStore, TaskTransaction
from axc_agent_engine.tasks.requirements import check_requirements
from axc_agent_engine.tasks.schema import content_hash
from axc_agent_engine.tasks.state import transition


@dataclass(frozen=True)
class VerificationInput:
	record: TaskRecord
	check: AcceptanceCheck
	requirements: tuple[RequirementRevision, ...]
	artifacts: TaskArtifactStore
	related_tasks: tuple[TaskRecord, ...] = ()


Verifier = Callable[[VerificationInput], Awaitable[VerificationRecord]]


class VerifierRegistry:
	def __init__(self) -> None:
		self._verifiers: dict[str, Verifier] = {}
		self._declarations: dict[str, tuple[str, dict]] = {}

	def register(self, verifier_id: str, verifier: Verifier, *, description: str, rule_schema: dict) -> None:
		if not verifier_id or verifier_id in self._verifiers or not callable(verifier):
			raise ValueError("Verifier ID must be unique and the verifier callable")
		from axc_agent_engine.tasks.schema import validate_schema

		if not isinstance(description, str) or not description.strip():
			raise ValueError("Verifier description must be non-empty English text")
		validate_schema(rule_schema)
		self._declarations[verifier_id] = (description, deepcopy(rule_schema))
		self._verifiers[verifier_id] = verifier

	def require(self, verifier_id: str) -> Verifier:
		if verifier_id not in self._verifiers:
			raise TaskError(TaskErrorCode.MISSING_REFERENCE, f"Verifier not registered: {verifier_id}")
		return self._verifiers[verifier_id]

	def validate_check(self, check: AcceptanceCheck, *, model_proposal: bool = False) -> None:
		from axc_agent_engine.tasks.errors import CorrectableTaskError
		from axc_agent_engine.tasks.schema import validate_output

		try:
			self.require(check.verifier_id)
			validate_output(check.rule, self._declarations[check.verifier_id][1])
		except TaskError as exc:
			if model_proposal:
				raise CorrectableTaskError(
					str(exc) + "; select a declared verifier and follow its rule schema"
				) from exc
			raise

	def parameter_schema(self, schema: dict) -> dict:
		from axc_agent_engine.tasks.schema import nested_schema

		result = deepcopy(schema)
		if "AcceptanceCheck" not in result.get("$defs", {}):
			return result
		base = result["$defs"]["AcceptanceCheck"]
		variants = []
		for index, (name, (description, rule)) in enumerate(self._declarations.items()):
			branch = deepcopy(base)
			branch["description"] = description
			branch["properties"]["verifier_id"] = {"type": "string", "enum": [name]}
			branch["properties"]["rule"] = nested_schema(
				rule,
				f"#/$defs/AcceptanceCheck/oneOf/{index}/properties/rule",
			)
			branch["required"] = list(dict.fromkeys([*branch.get("required", []), "rule"]))
			variants.append(branch)
		check_schema: dict = {"oneOf": variants} if variants else {"not": {}}
		result["$defs"]["AcceptanceCheck"] = check_schema
		return result


def result_hash(result: TaskResult) -> str:
	return content_hash(result.model_dump(mode="json"))


def begin_verification(tx: TaskTransaction, lease: TaskLease) -> TaskRecord:
	record = owned_task(tx, lease)
	check_ancestors(tx, record.contract)
	check_requirements(tx, record.contract)
	updated = transition(record, TaskStatus.VERIFYING, "verification_started")
	tx.save_task(updated)
	return updated


def finish_verification(tx: TaskTransaction, lease: TaskLease, checks: tuple[VerificationRecord, ...]) -> TaskRecord:
	from axc_agent_engine.tasks.lifecycle import cancel_children, unsettled_descendants

	record = owned_task(tx, lease)
	check_ancestors(tx, record.contract)
	check_requirements(tx, record.contract)
	if record.status != TaskStatus.VERIFYING:
		raise TaskError(TaskErrorCode.INVALID_TRANSITION, "Task is not being verified")
	result = record.attempts[-1].result
	if result is None:
		raise TaskError(TaskErrorCode.INVALID_CONTRACT, "No candidate result to verify")
	_validate_checks(record, checks, result)
	passed = all(check.passed for check in checks) and not result.unfulfilled_requirements
	if passed:
		_require_children(tx, record)
		status = TaskStatus.ACCEPTED
	else:
		cancel_children(tx, lease.task_id)
		status = TaskStatus.READY if len(record.attempts) < record.contract.policy.max_attempts else TaskStatus.FAILED
		if _uncontained_effects(record) or unsettled_descendants(tx, lease.task_id):
			status = TaskStatus.BLOCKED
	attempt = record.attempts[-1].model_copy(
		update={"verifications": checks, "reconciliation_required": status == TaskStatus.BLOCKED}
	)
	if status == TaskStatus.BLOCKED and unsettled_descendants(tx, lease.task_id):
		attempt = attempt.model_copy(update={"settlement": SettlementStatus.UNKNOWN})
	reason = "verified" if passed else "verification_rejected"
	if status == TaskStatus.BLOCKED:
		reason = "verification_rejected_with_effects"
	updated = transition(replace_attempt(record, attempt), status, reason)
	tx.save_task(updated)
	return updated


def _uncontained_effects(record: TaskRecord) -> bool:
	attempt = record.attempts[-1]
	if not attempt.effects:
		return False
	assert attempt.result is not None
	workspace = attempt.workspace
	if workspace is None or workspace.patch is None or workspace.patch not in attempt.result.artifacts:
		return True
	return any(effect.status != "known" or effect.boundary != "workspace" for effect in attempt.effects)


def _validate_checks(record: TaskRecord, checks: tuple[VerificationRecord, ...], result: TaskResult) -> None:
	expected = {check.check_id: check for check in record.contract.checks}
	if len(checks) != len(expected) or {check.check_id for check in checks} != set(expected):
		raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Verification must cover every required check exactly once")
	for check in checks:
		if check.verifier_id != expected[check.check_id].verifier_id:
			raise TaskError(TaskErrorCode.FORBIDDEN, "Wrong verifier for acceptance check")
		if check.result_hash != result_hash(result) or check.contract_hash != record.contract.digest:
			raise TaskError(TaskErrorCode.REVISION_CONFLICT, "Evidence refers to different result or contract")
		if any(ref.scope_id != record.contract.scope_id for ref in check.evidence):
			raise TaskError(TaskErrorCode.FORBIDDEN, "Evidence belongs to another scope")


def _require_children(tx: TaskTransaction, record: TaskRecord) -> None:
	from axc_agent_engine.tasks.submissions import require_children

	require_children(tx, record)
