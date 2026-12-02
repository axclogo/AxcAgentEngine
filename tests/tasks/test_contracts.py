"""Protocol failures must be rejected before dispatch. 协议错误必须在分发前拒绝。"""

import json

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.state import transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskContract, TaskRecord, TaskStatus
from axc_agent_engine.plugins.runtime.task_runtime.schema import validate_output
from tests.task_fixtures import contract


@pytest.mark.parametrize(
	"patch",
	[
		{"protocol_version": 2},
		{"protocol_version": True},
		{"unknown": True},
		{"agent_name": 12},
		{"requirements": [{"requirement_id": "R1", "revision": "1"}]},
		{"checks": []},
		{"dependencies": ["task"]},
		{"parent_task_id": "parent"},
		{"requirements": [{"requirement_id": "R1", "revision": 1}] * 2},
		{"checks": [{"check_id": "c", "verifier_id": "v", "requirement_ids": ["R1"]}] * 2},
		{"checks": [{"check_id": "c", "verifier_id": "v", "requirement_ids": ["missing"]}]},
	],
)
def test_invalid_wire_contract_rejected(patch):
	data = contract().model_dump(mode="json")
	data.update(patch)
	with pytest.raises(InvalidTaskError):
		TaskContract.model_validate_json(json.dumps(data))


def test_schema_validates_nested_values_and_extra_fields():
	schema = {
		"type": "object",
		"properties": {
			"items": {
				"type": "array",
				"items": {
					"type": "object",
					"properties": {"count": {"type": "integer"}},
					"required": ["count"],
					"additionalProperties": False,
				},
			}
		},
		"required": ["items"],
		"additionalProperties": False,
	}
	validate_output({"items": [{"count": 3}]}, schema)
	with pytest.raises(TaskError):
		validate_output({"items": [{"count": "3"}]}, schema)
	with pytest.raises(TaskError):
		validate_output({"items": [{"count": 3, "success": True}]}, schema)


def test_remote_schema_reference_is_never_fetched():
	data = contract().model_dump(mode="json")
	data["output_schema"] = {"$ref": "https://invalid.example/schema"}
	with pytest.raises((InvalidTaskError, TaskError), match="External schema"):
		TaskContract.model_validate_json(json.dumps(data))


def test_execution_cannot_jump_to_accepted():
	record = TaskRecord(contract=contract(), status=TaskStatus.RUNNING)
	with pytest.raises(TaskError, match="Illegal transition"):
		transition(record, TaskStatus.ACCEPTED, "model said done")


def test_terminal_history_cannot_be_rewritten():
	record = TaskRecord(contract=contract(), status=TaskStatus.ACCEPTED)
	with pytest.raises(TaskError):
		transition(record, TaskStatus.CANCELLED, "batch timeout")


def test_schema_data_is_not_misinterpreted_as_schema_keywords():
	value = {"$id": "https://example.test", "$ref": "literal data"}
	validate_output(value, {"const": value})
	validate_output(value, {"properties": {"$id": {"type": "string"}, "$ref": {"type": "string"}}})


def test_local_schema_references_are_checked():
	validate_output(2, {"$defs": {"n": {"type": "integer"}}, "$ref": "#/$defs/n"})
	with pytest.raises(TaskError, match="reference"):
		validate_output(2, {"$ref": "#/$defs/missing"})
	with pytest.raises(TaskError):
		validate_output(2, {"$ref": "#"})


@pytest.mark.parametrize(
	"schema", [{"type": "imaginary"}, {"$id": "urn:other"}, {"$schema": "http://json-schema.org/draft-07/schema#"}]
)
def test_invalid_schema_dialects_and_rebasing_are_rejected(schema):
	with pytest.raises(TaskError):
		validate_output(2, schema)


def test_result_references_cannot_duplicate_or_contradict():
	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskLease, TaskResult

	lease = TaskLease(scope_id="project", task_id="task", attempt_id="attempt", worker_id="worker", fence=1)
	ref = artifact_reference(lease, b"data", "text/plain")
	result = TaskResult(
		task_id="task", attempt_id="attempt", contract_hash=contract().digest, output={}, completed_requirements=("R1",)
	)
	for changes in ({"unfulfilled_requirements": ("R1",)}, {"artifacts": (ref, ref)}):
		with pytest.raises(InvalidTaskError):
			TaskResult.model_validate_json(result.model_copy(update=changes).model_dump_json())
	with pytest.raises(InvalidTaskError, match="task scope"):
		TaskContract.model_validate_json(
			contract(inputs=(ref,)).model_copy(update={"scope_id": "other"}).model_dump_json()
		)


def test_machine_constraints_and_workspace_paths_must_be_explicit():
	from axc_agent_engine.plugins.runtime.task_runtime.models import Constraint, WorkspaceSpec

	with pytest.raises(InvalidTaskError, match="explicit values"):
		Constraint(constraint_id="C", text="禁止", kind="forbidden_capabilities")
	for path in ("../outside", ".git/config", "/tmp/shared", "src\\escape"):
		with pytest.raises(InvalidTaskError, match="cannot escape"):
			WorkspaceSpec(base_revision="a" * 40, allowed_paths=(path,))
