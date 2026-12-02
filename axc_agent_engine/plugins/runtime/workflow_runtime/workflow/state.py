"""Build a resume plan from a stored checkpoint. 从已存储的检查点构建恢复计划。"""

from __future__ import annotations

from typing import Any

from axc_agent_engine.extensions.checkpoint import Checkpoint, CheckpointStatus
from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.extensions.workflow import WorkflowResumePlan, WorkflowResumeRequest


def session_id_from_checkpoint(checkpoint: Checkpoint) -> str:
	metadata = checkpoint.state.get("metadata", {})
	if not isinstance(metadata, dict):
		raise TypeError("Invalid checkpoint metadata")
	session_id = metadata.get("session_id", checkpoint.metadata.get("session_id", ""))
	if not isinstance(session_id, str):
		raise TypeError("Invalid checkpoint session_id")
	return session_id


def resume_snapshot_from_checkpoint(checkpoint: Checkpoint) -> dict[str, Any]:
	state = checkpoint.state
	if not isinstance(state.get("system_prompt"), str):
		raise StateConflictError(f"Checkpoint {checkpoint.id} requires its recorded system_prompt")
	from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

	current_execution_hooks().validate_resume(checkpoint)
	if checkpoint.kind == "por" and "strategy" not in state:
		raise ValueError("POR checkpoint requires an explicit strategy and strategy_state")
	cursor = state.get("cursor", {})
	usage = state.get("usage", {})
	if not isinstance(cursor, dict) or not isinstance(usage, dict):
		raise TypeError("Checkpoint cursor and usage must be objects")
	snapshot = {
		"strategy": state.get("strategy"),
		"strategy_state": state.get("strategy_state"),
		"state_version": state.get("state_version"),
		"sequence": checkpoint.sequence,
		"owner": state.get("owner", {}),
		"session_seed": state["fork_state"]
		if checkpoint.sequence == 1 and "forked_from" in checkpoint.metadata
		else None,
		"forked_from": checkpoint.metadata.get("forked_from"),
		"inbox": state.get("inbox", {}),
		"plugin_scopes": state.get("plugin_scopes", {}),
		"unsettled_writes": state.get("unsettled_writes", {}),
		"current_round": cursor.get("current_round", 0),
		"messages": state.get("messages", []),
		"system_prompt": state["system_prompt"],
		"input_tokens": usage.get("input_tokens", 0),
		"output_tokens": usage.get("output_tokens", 0),
		"metadata": state.get("metadata", {}),
	}
	if (
		checkpoint.kind == "execution"
		and checkpoint.status == CheckpointStatus.COMPLETED
		and state.get("phase") == "done"
	):
		result = state.get("result")
		if not isinstance(result, str):
			raise ValueError("Completed checkpoint requires a text result")
		snapshot["result"] = result
		snapshot["result_metadata"] = state.get("result_metadata", {})
	return snapshot


async def prepare_resume_plan(request: WorkflowResumeRequest) -> WorkflowResumePlan:
	if request.checkpoint_store is None:
		return WorkflowResumePlan(run_id=request.run_id, kind="handler")
	checkpoint = await request.checkpoint_store.get_latest_checkpoint(request.run_id)
	return WorkflowResumePlan(
		run_id=request.run_id,
		kind=checkpoint.kind,
		session_id=session_id_from_checkpoint(checkpoint),
		snapshot=resume_snapshot_from_checkpoint(checkpoint),
		metadata={**checkpoint.metadata, "checkpoint_id": checkpoint.id},
	)
