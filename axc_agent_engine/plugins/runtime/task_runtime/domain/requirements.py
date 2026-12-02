"""Requirement revisions and checked delegation inheritance. 需求版本与受校验的委派继承。"""

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import check_ancestors
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import TERMINAL_STATUSES, transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	RequirementCheck,
	RequirementRevision,
	RequirementVersion,
	TaskContract,
	TaskRecord,
	TaskStatus,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskStore, TaskTransaction


class RequirementService:
	def __init__(self, store: TaskStore, scope_id: str) -> None:
		self._store = store
		self.scope_id = scope_id

	async def create(self, requirement: RequirementRevision) -> RequirementRevision:
		if requirement.scope_id != self.scope_id or requirement.revision != 1:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, "Initial requirement must use this scope and revision 1"
			)
		snapshot = RequirementRevision.model_validate_json(requirement.model_dump_json())
		await self._store.transact(self.scope_id, lambda tx: tx.put_requirement(snapshot))
		return snapshot

	async def get_latest(self, requirement_id: str) -> RequirementRevision:
		return await self._store.read(self.scope_id, lambda tx: tx.requirement(requirement_id))

	async def get_revision(self, requirement_id: str, *, revision: int) -> RequirementRevision:
		if type(revision) is not int or revision < 1:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Requirement {requirement_id}: revision must be positive"
			)
		return await self._store.read(self.scope_id, lambda tx: tx.requirement(requirement_id, revision))

	async def revise(self, requirement: RequirementRevision, *, expected_revision: int) -> RequirementRevision:
		if type(expected_revision) is not int or expected_revision < 1:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT,
				f"Requirement {requirement.requirement_id}: expected_revision must be positive",
			)
		if requirement.scope_id != self.scope_id or requirement.revision != expected_revision + 1:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, "Revision must increment the expected version in this scope"
			)
		snapshot = RequirementRevision.model_validate_json(requirement.model_dump_json())

		def apply(tx: TaskTransaction) -> RequirementRevision:
			current = tx.requirement(snapshot.requirement_id)
			if current.revision != expected_revision:
				raise TaskConflictError(
					TaskErrorCode.REVISION_CONFLICT, f"Requirement {snapshot.requirement_id} changed concurrently"
				)
			tx.put_requirement(snapshot)
			_invalidate_tasks(tx, snapshot.requirement_id)
			return snapshot

		return await self._store.transact(self.scope_id, apply)


def requirement_versions(tx: TaskTransaction, task_id: str) -> RequirementCheck:
	"""Inspect pinned versions without invalidating historical accepted results. 只读引用版本，不改变历史验收结果。"""
	pending, seen, versions = [task_id], set(), []
	while pending:
		current_id = pending.pop()
		if current_id in seen:
			continue
		seen.add(current_id)
		contract = tx.task(current_id).contract
		for ref in contract.requirements:
			versions.append(
				RequirementVersion(
					task_id=current_id,
					requirement_id=ref.requirement_id,
					revision=ref.revision,
					latest_revision=tx.requirement(ref.requirement_id).revision,
				)
			)
		pending.extend(reversed(contract.dependencies))
	return RequirementCheck(task_id=task_id, versions=tuple(versions))


def _invalidate_tasks(tx: TaskTransaction, requirement_id: str) -> None:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import cancel_task

	affected = _affected_tasks(tx.tasks(), requirement_id)
	for item in tx.tasks():
		record = tx.task(item.contract.task_id)
		if record.status in TERMINAL_STATUSES or record.contract.task_id not in affected:
			continue
		if record.status in {TaskStatus.RUNNING, TaskStatus.SUBMITTED, TaskStatus.VERIFYING}:
			cancel_task(tx, record.contract.task_id, record.state_version, "requirement_revision_changed")
			continue
		elif record.status == TaskStatus.CANCEL_REQUESTED:
			continue
		elif record.attempts and record.attempts[-1].reconciliation_required:
			cancel_task(tx, record.contract.task_id, record.state_version, "requirement_revision_changed")
			continue
		else:
			updated = transition(record, TaskStatus.SUPERSEDED, "requirement_revision_changed")
		tx.save_task(updated)


def _affected_tasks(records: list[TaskRecord], requirement_id: str) -> set[str]:
	affected = {
		item.contract.task_id
		for item in records
		if any(ref.requirement_id == requirement_id for ref in item.contract.requirements)
	}
	while True:
		expanded = affected | {
			item.contract.task_id
			for item in records
			if item.contract.parent_task_id in affected or set(item.contract.dependencies) & affected
		}
		if expanded == affected:
			return affected
		affected = expanded


def check_requirements(tx: TaskTransaction, contract: TaskContract) -> tuple[RequirementRevision, ...]:
	revisions = _check_direct_requirements(tx, contract)
	pending, visited = list(contract.dependencies), {contract.task_id}
	while pending:
		task_id = pending.pop()
		if task_id in visited:
			continue
		visited.add(task_id)
		dependency = tx.task(task_id).contract
		_check_direct_requirements(tx, dependency)
		pending.extend(dependency.dependencies)
	return revisions


def _check_direct_requirements(tx: TaskTransaction, contract: TaskContract) -> tuple[RequirementRevision, ...]:
	revisions = tuple(tx.requirement(ref.requirement_id, ref.revision) for ref in contract.requirements)
	constraints = {item.constraint_id: item for item in contract.constraints}
	if len(constraints) != len(contract.constraints):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Duplicate constraint IDs")
	for revision in revisions:
		if tx.requirement(revision.requirement_id).revision != revision.revision:
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task refers to an outdated requirement")
		if revision.unresolved:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Resolve requirement questions before execution")
		for constraint in revision.constraints:
			if constraints.get(constraint.constraint_id) != constraint:
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Required constraint was omitted or changed")
	return revisions


def check_parent(tx: TaskTransaction, contract: TaskContract) -> None:
	if contract.parent_task_id is None:
		return
	check_ancestors(tx, contract)
	parent = tx.task(contract.parent_task_id)
	parent_refs = {ref.requirement_id: ref.revision for ref in parent.contract.requirements}
	if any(parent_refs.get(ref.requirement_id) != ref.revision for ref in contract.requirements):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Child requirements must come from the parent")
	if any(item not in contract.constraints for item in parent.contract.constraints):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Child cannot drop inherited constraints")
	if contract.policy.max_depth > parent.contract.policy.max_depth:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Child cannot increase delegation depth")
	_check_child_limits(parent.contract, contract)
	children = [item for item in tx.tasks() if item.contract.parent_task_id == parent.contract.task_id]
	if len(children) >= parent.contract.policy.max_children:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Parent child-task budget exhausted")
	ancestors = {contract.task_id}
	ancestor: TaskRecord | None = parent
	while ancestor:
		if ancestor.contract.task_id in ancestors or ancestor.contract.task_id in contract.dependencies:
			raise InvalidTaskError(TaskErrorCode.DEPENDENCY_CYCLE, "Child cannot depend on an ancestor")
		ancestors.add(ancestor.contract.task_id)
		if len(ancestors) > contract.policy.max_depth:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Delegation depth exhausted")
		_check_total_budget(tx, ancestor)
		parent_id = ancestor.contract.parent_task_id
		ancestor = tx.task(parent_id) if parent_id else None
	_check_child_inputs(tx, tx.task(contract.parent_task_id).contract, contract)


def _check_child_limits(parent: TaskContract, child: TaskContract) -> None:
	from pathlib import PurePosixPath

	for field in (
		"max_children",
		"max_attempts",
		"max_total_tasks",
		"execution_timeout_seconds",
		"max_result_submissions",
	):
		if getattr(child.policy, field) > getattr(parent.policy, field):
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, f"Child cannot increase {field}")
	if child.workspace is None:
		return
	if parent.workspace is None or child.workspace.base_revision != parent.workspace.base_revision:
		raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Child workspace must use the parent's pinned base")
	if any(
		not any(PurePosixPath(path).is_relative_to(base) for base in parent.workspace.allowed_paths)
		for path in child.workspace.allowed_paths
	):
		raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Child cannot broaden workspace paths")


def _check_total_budget(tx: TaskTransaction, ancestor: TaskRecord) -> None:
	records = tx.tasks()
	descendants = {ancestor.contract.task_id}
	while True:
		expanded = descendants | {
			item.contract.task_id for item in records if item.contract.parent_task_id in descendants
		}
		if expanded == descendants:
			break
		descendants = expanded
	if len(descendants) >= ancestor.contract.policy.max_total_tasks:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Ancestor total-task budget exhausted")


def _check_child_inputs(tx: TaskTransaction, parent: TaskContract, child: TaskContract) -> None:
	visible_artifacts = set(parent.inputs)
	for dependency_id in child.dependencies:
		current = tx.task(dependency_id)
		while current.contract.parent_task_id != parent.task_id:
			if current.contract.task_id in parent.dependencies:
				break
			if current.contract.parent_task_id is None:
				raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Child dependency is outside inherited task inputs")
			current = tx.task(current.contract.parent_task_id)
	for dependency_id in parent.dependencies:
		dependency = tx.task(dependency_id)
		if dependency.status == TaskStatus.ACCEPTED and dependency.attempts[-1].result is not None:
			visible_artifacts.update(dependency.attempts[-1].result.artifacts)
	for item in tx.tasks():
		if item.contract.parent_task_id == parent.task_id and item.status == TaskStatus.ACCEPTED:
			result = item.attempts[-1].result
			assert result is not None
			visible_artifacts.update(result.artifacts)
	if not set(child.inputs) <= visible_artifacts:
		raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Child artifact inputs are outside inherited authority")
