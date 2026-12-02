"""Published references and model schemas agree exactly. 发布引用与模型 Schema 逐字段一致。"""

import pytest

from axc_agent_engine.host import ArtifactRef, CandidateOutput
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import model_protocol
from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import DependencyContext
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskLease
from axc_agent_engine.plugins.runtime.task_runtime.proposals import Delegation
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json, validate_output
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider
from tests.task_fixtures import candidate_response


def reference():
	lease = TaskLease(scope_id="scope", task_id="coder", attempt_id="attempt", worker_id="worker", fence=1)
	return artifact_reference(lease, b"count=1", "text/x-python").model_dump(mode="json")


def test_published_reference_matches_required_fields_in_all_model_schemas():
	ref = reference()
	for schema in (
		ArtifactRef.model_json_schema(),
		model_protocol()["candidate_schema"]["$defs"]["ArtifactRef"],
		Delegation.model_json_schema()["$defs"]["ArtifactRef"],
		DependencyContext.model_json_schema()["$defs"]["ArtifactRef"],
	):
		assert set(schema["required"]) == set(schema["properties"]) == set(ref)
		projected = {
			"type": "object",
			"properties": {key: schema["properties"][key] for key in schema["required"]},
			"required": schema["required"],
			"additionalProperties": False,
		}
		validate_output(ref, projected)


@pytest.mark.parametrize("version", [None, True, 1.0, 2, "1"])
def test_incomplete_or_invalid_reference_version_is_rejected(version):
	ref = reference()
	if version is None:
		del ref["protocol_version"]
	else:
		ref["protocol_version"] = version
	with pytest.raises(InvalidTaskError, match="protocol_version"):
		ArtifactRef.model_validate_json(canonical_json(ref))
	with pytest.raises(InvalidTaskError, match="protocol_version"):
		CandidateOutput.model_validate_json(
			canonical_json({"output": {}, "completed_requirements": ["R1"], "artifacts": [ref]})
		)


class SchemaForwardingModel(SequenceLLMProvider):
	def __init__(self, child=None, standard_ref=False):
		super().__init__([])
		self.child = child
		self.standard_ref = standard_ref

	async def chat(self, messages, tools=None, **kwargs):
		import json

		from axc_agent_engine.plugins.runtime.task_runtime.domain.context import TASK_PROMPT_PREFIX
		from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
		from tests.plugins.test_collaboration_plugin import proposal
		from tests.tasks.test_information_flow import call

		step = len(self.calls)
		self.calls.append(messages)
		if step == 0 and self.child:
			text = next(m["content"] for m in messages if m["content"].startswith(TASK_PROMPT_PREFIX))
			schema = decode_context(json.loads(text[len(TASK_PROMPT_PREFIX) :]))["protocol"]["candidate_schema"]
			ref = schema["$defs"]["ArtifactRef"]
			args = proposal(self.child)
			args["agent_name"] = self.child
			args["output_schema"] = {
				"type": "object",
				"additionalProperties": False,
				"properties": {key: ref["properties"][key] for key in ref["required"]},
				"required": ref["required"],
			}
			if self.standard_ref:
				args["output_schema"] = {"$ref": "#/$defs/ArtifactRef"}
			return call("delegate_task", args)
		if step == 0:
			return call("publish_task_artifact", {"content": "count=1", "media_type": "text/x-python"})
		if step == 1 and self.child:
			return call("wait_task", {"task_id": self.child})
		value = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "tool"))
		ref = value["attempts"][-1]["result"]["output"] if self.child else value
		return candidate_response(canonical_json({"output": ref, "artifacts": [ref], "completed_requirements": ["R1"]}))


@pytest.mark.parametrize("standard_ref", [False, True])
async def test_actual_three_level_requests_forward_published_reference_unchanged(store, tmp_path, standard_ref):
	from dataclasses import replace

	from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, VerificationRecord
	from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry, result_hash
	from tests.task_fixtures import contract
	from tests.tasks.test_information_flow import load_model, make_engine
	from tests.tasks.test_runtime import resources

	async def verify(request):
		candidate = request.record.attempts[-1].result
		refs = candidate.artifacts
		passed = len(refs) == 1 and candidate.output == refs[0].model_dump(mode="json")
		passed = passed and refs[0].producer_task_id == "coder" and await request.artifacts.read(refs[0]) == b"count=1"
		return VerificationRecord(
			check_id=request.check.check_id,
			verifier_id=request.check.verifier_id,
			contract_hash=request.record.contract.digest,
			result_hash=result_hash(candidate),
			passed=passed,
			evidence=refs,
			detail="Checked exact content, full reference and coder provenance.",
		)

	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	engine = make_engine(replace(resources(store), verifiers=verifiers))
	try:
		for name, child in (("lead", "planner"), ("planner", "coder"), ("coder", None)):
			await load_model(engine, tmp_path / f"{name}.yaml", name, SchemaForwardingModel(child, standard_ref))
		await engine.capabilities.require(TASKS).requirements.create(
			RequirementRevision(
				scope_id="project", requirement_id="R1", revision=1, source_text="发布 count=1 原文并转交完整引用"
			)
		)
		root = contract("lead").model_copy(
			update={"agent_name": "lead", "output_schema": ArtifactRef.model_json_schema()}
		)
		await engine.capabilities.require(TASKS).submit_task(root, "root")
		result = await engine.capabilities.require(TASKS).execute_task("lead")
		assert result.status == "accepted", result.attempts[-1].error
		for name in ("lead", "planner", "coder"):
			record = await engine.capabilities.require(TASKS).get_task(name)
			assert record.status == "accepted"
			assert record.attempts[-1].result.output == result.attempts[-1].result.output
			assert record.attempts[-1].verifications[0].passed
			assert_protocol_record_schema(record)
			from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import dependency_context

			dependency_ref = dependency_context(record).model_dump(mode="json")["candidate"]["artifacts"][0]
			assert dependency_ref == record.attempts[-1].result.output
			assert set(dependency_ref) == set(ArtifactRef.model_json_schema()["required"])
			assert all(effect.status == "known" for effect in record.attempts[-1].effects)
	finally:
		await engine.close()


@pytest.mark.parametrize("location", ["root", "property", "items"])
async def test_standard_artifact_schema_is_frozen_at_submission(service, location):
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskContract
	from tests.task_fixtures import contract

	ref = {"$ref": "#/$defs/ArtifactRef"}
	schema = ref
	if location == "property":
		schema = {"type": "object", "properties": {"reference": ref}, "required": ["reference"]}
	elif location == "items":
		schema = {"type": "array", "items": ref}
	data = contract().model_dump(mode="json")
	data["output_schema"] = schema
	item = TaskContract.model_validate_json(canonical_json(data))
	assert "$defs" not in schema
	assert item.output_schema["$defs"]["ArtifactRef"] == ArtifactRef.model_json_schema()
	first = await service.submit(item, "same")
	second = await service.submit(TaskContract.model_validate_json(canonical_json(data)), "same")
	assert first == second and first.contract.digest == item.digest
	value = reference()
	validate_output(
		{"reference": value} if location == "property" else [value] if location == "items" else value,
		first.contract.output_schema,
	)


def test_reserved_schema_override_and_unknown_external_references_are_rejected():
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.schema import bind_artifact_schema

	with pytest.raises(TaskError, match="cannot be overridden"):
		bind_artifact_schema({"$ref": "#/$defs/ArtifactRef", "$defs": {"ArtifactRef": {"type": "string"}}})
	for ref in ("#/$defs/UnknownRecord", "https://example.invalid/schema.json"):
		with pytest.raises(TaskError):
			bind_artifact_schema({"$ref": ref})
	literal = {"const": {"$ref": "#/$defs/ArtifactRef"}}
	assert bind_artifact_schema(literal) == literal


def assert_protocol_record_schema(value):
	from axc_agent_engine.plugins.runtime.task_runtime.models import ProtocolRecord

	if isinstance(value, ProtocolRecord):
		data = value.model_dump(mode="json")
		schema = value.model_json_schema()
		assert set(data) == set(schema["properties"])
		validate_output(data, schema)
		for name in type(value).model_fields:
			assert_protocol_record_schema(getattr(value, name))
	elif isinstance(value, tuple | list):
		for child in value:
			assert_protocol_record_schema(child)
