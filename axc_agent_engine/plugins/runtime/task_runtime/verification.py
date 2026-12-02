"""Acceptance records bind checks to exact candidate content. 验收记录绑定规则和确定候选内容。"""

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass

from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskError,
	TaskErrorCode,
	TaskNotFoundError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AcceptanceCheck,
	RequirementRevision,
	TaskRecord,
	TaskResult,
	VerificationRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskArtifactStore
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash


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

	def register_verifier(self, verifier_id: str, verifier: Verifier, *, description: str, rule_schema: dict) -> None:
		if not verifier_id or verifier_id in self._verifiers or not callable(verifier):
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Verifier {verifier_id}: ID must be unique and verifier callable"
			)
		from axc_agent_engine.plugins.runtime.task_runtime.schema import validate_schema

		if not isinstance(description, str) or not description.strip():
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Verifier {verifier_id}: description must be non-empty"
			)
		validate_schema(rule_schema)
		self._declarations[verifier_id] = (description, deepcopy(rule_schema))
		self._verifiers[verifier_id] = verifier

	def get_verifier(self, verifier_id: str) -> Verifier:
		if verifier_id not in self._verifiers:
			raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, f"Verifier not registered: {verifier_id}")
		return self._verifiers[verifier_id]

	def _validate_check(self, check: AcceptanceCheck, *, model_proposal: bool = False) -> None:
		from axc_agent_engine.plugins.runtime.task_runtime.errors import CorrectableTaskError
		from axc_agent_engine.plugins.runtime.task_runtime.schema import validate_output

		try:
			self.get_verifier(check.verifier_id)
			validate_output(check.rule, self._declarations[check.verifier_id][1])
		except TaskError as exc:
			if model_proposal:
				raise CorrectableTaskError(
					str(exc) + "; select a declared verifier and follow its rule schema"
				) from exc
			raise

	def _parameter_schema(self, schema: dict) -> dict:
		from axc_agent_engine.plugins.runtime.task_runtime.schema import nested_schema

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
