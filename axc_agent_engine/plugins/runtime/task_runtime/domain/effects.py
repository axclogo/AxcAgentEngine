"""Persist write intent before invoking a tool. 调用工具之前持久记录写入意图。"""

import uuid
from pathlib import Path
from typing import Literal

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import executing_task, owned_task, replace_attempt
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskEffect, TaskLease
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction, WorkspaceHandle
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash


def begin_effect(tx: TaskTransaction, lease: TaskLease, tool_name: str, arguments: dict) -> TaskEffect:
	record = executing_task(tx, lease)
	effect = TaskEffect(
		effect_id=uuid.uuid4().hex,
		tool_name=tool_name,
		arguments_hash=content_hash(arguments),
		arguments=arguments,
		started_at=tx.now,
	)
	attempt = record.attempts[-1].model_copy(update={"effects": (*record.attempts[-1].effects, effect)})
	updated = replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1})
	tx.save_task(updated)
	return effect


def finish_effect(
	tx: TaskTransaction,
	lease: TaskLease,
	effect_id: str,
	outcome: tuple[bool, dict | None],
	workspace: WorkspaceHandle | None = None,
) -> None:
	known, partial_result = outcome
	record = owned_task(tx, lease)
	effects = list(record.attempts[-1].effects)
	indexes = [index for index, effect in enumerate(effects) if effect.effect_id == effect_id]
	if not indexes or effects[indexes[0]].status != "in_flight":
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Write intent is missing or already settled")
	index = indexes[0]
	effects[index] = effects[index].model_copy(
		update={
			"status": "known" if known else "outcome_unknown",
			"partial_result": partial_result,
			"boundary": effect_boundary(workspace, lease.attempt_id, effects[index].tool_name, partial_result),
		}
	)
	attempt = record.attempts[-1].model_copy(update={"effects": tuple(effects)})
	updated = replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1})
	tx.save_task(updated)


def file_effect_receipt(path: Path) -> dict:
	"""Attest the actual builtin mutation target, never a model claim. 证明内置工具的实际写入目标，不接受模型声明。"""
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding

	binding = current_binding()
	if binding is None or binding.workspace is None:
		return {}
	root = Path(binding.workspace.root).resolve()
	return {"workspace_effect": {"attempt_id": binding.lease.attempt_id, "path": path.relative_to(root).as_posix()}}


def effect_boundary(
	workspace: WorkspaceHandle | None, attempt_id: str, tool_name: str, output: dict | None
) -> Literal["external", "workspace"]:
	if workspace is None:
		return "external"
	if tool_name in {"file_write", "file_edit", "file_append"} and output is not None:
		receipt = output["metadata"].get("workspace_effect")
		if receipt is not None:
			if receipt["attempt_id"] != attempt_id:
				raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "File effect belongs to another attempt")
			return "workspace"
	if tool_name in {"shell", "python_exec", "pip_install", "execute_code", "run_code"} and workspace.contains_effects:
		return "workspace"
	return "external"
