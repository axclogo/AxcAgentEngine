"""Strict tool-only results with bounded correction and durable dispositions. 严格工具提交、有界纠错与持久处置。"""

import json

import pytest
from jsonschema import Draft202012Validator, ValidationError

from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.host import BranchReplacement
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import ContextBuilder
from axc_agent_engine.plugins.runtime.task_runtime.domain.result_tools import ResultTools
from axc_agent_engine.plugins.runtime.task_runtime.domain.submissions import (
	ReplacementProposal,
	replace_branch,
	require_children,
)
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError, TaskExecutionError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskStatus, VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.task_runtime.schema import candidate_schema
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry, result_hash
from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import execute_tool
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response, _write_agent_yaml
from tests.host import host_engine
from tests.task_fixtures import candidate_response, contract
from tests.tasks.test_runtime import resources, response


async def task_engine(service, tmp_path, responses):
	engine = host_engine(runtime_plugins=(task_runtime_plugin(resources(service.store)),))
	provider = SequenceLLMProvider(responses)
	path = _write_agent_yaml(str(tmp_path), "worker")
	await engine.load_agent_template(path).instantiate(models=AgentModels(default=provider))
	await engine.capabilities.require(TASKS).submit_task(contract(), "root")
	return engine, provider


async def test_invalid_submission_can_be_corrected_in_same_attempt(service, tmp_path):
	engine, model = await task_engine(
		service, tmp_path, [candidate_response(response(0)), candidate_response(response())]
	)
	try:
		record = await engine.capabilities.require(TASKS).execute_task("task")
		assert record.status == TaskStatus.ACCEPTED
		assert len(record.attempts) == 1 and record.attempts[0].result_submissions == 2
		assert record.attempts[0].effects == ()
		assert "minimum" in model.calls[1][-1]["content"]
		assert len(model.calls) == 2
	finally:
		await engine.close()


async def test_submission_limit_is_durable_and_stops_without_fourth_call(service, tmp_path):
	engine, model = await task_engine(service, tmp_path, [candidate_response(response(0))])
	try:
		with pytest.raises((TaskError, TaskExecutionError), match="submission retry limit exceeded"):
			await engine.capabilities.require(TASKS).execute_task("task")
		record = await engine.capabilities.require(TASKS).get_task("task")
		assert record.status != TaskStatus.ACCEPTED
		assert record.attempts[0].result_submissions == 3
		assert record.attempts[0].proposed_result is None
		assert len(model.calls) == 3
	finally:
		await engine.close()


@pytest.mark.parametrize("text", [response(), "```json\n" + response() + "\n```", "Finished"])
async def test_terminal_text_is_never_a_candidate(service, tmp_path, text):
	engine, _ = await task_engine(service, tmp_path, [_response(text)])
	try:
		with pytest.raises(TaskError, match="未提交结果"):
			await engine.capabilities.require(TASKS).execute_task("task")
		assert (await engine.capabilities.require(TASKS).get_task("task")).attempts[0].result_submissions == 0
	finally:
		await engine.close()


async def test_successful_submission_stops_remaining_calls_and_text(service, tmp_path):
	message = candidate_response(response())
	message.message.tool_calls.append(
		{
			"id": "ignored",
			"type": "function",
			"function": {
				"name": "submit_task_result",
				"arguments": response(0),
			},
		}
	)
	message.message.content = "This text must never replace the candidate"
	engine, model = await task_engine(service, tmp_path, [message, _response("unreachable")])
	try:
		record = await engine.capabilities.require(TASKS).execute_task("task")
		assert record.status == TaskStatus.ACCEPTED
		assert record.attempts[0].result_submissions == 1
		assert len(model.calls) == 1
	finally:
		await engine.close()


def test_nested_output_schema_and_verifier_rules_are_closed_and_discoverable():
	from axc_agent_engine.plugins.runtime.task_runtime.models import AcceptanceCheck
	from axc_agent_engine.plugins.runtime.task_runtime.proposals import Delegation

	registry = VerifierRegistry()

	async def verifier(request):
		raise AssertionError("Not executed during validation")

	registry.register_verifier(
		"expected",
		verifier,
		description="Compare exact expected value",
		rule_schema={
			"type": "object",
			"properties": {"expected": {"$ref": "#/$defs/value"}},
			"$defs": {"value": {"type": "integer"}},
			"required": ["expected"],
			"additionalProperties": False,
		},
	)
	schema = registry._parameter_schema(Delegation.model_json_schema())
	branch = schema["$defs"]["AcceptanceCheck"]["oneOf"][0]
	assert branch["properties"]["verifier_id"]["enum"] == ["expected"]
	Draft202012Validator.check_schema(schema)
	for ident, rule in (("missing", {}), ("expected", {"expected": "string"})):
		with pytest.raises(ValueError):
			registry._validate_check(
				AcceptanceCheck(
					check_id="check",
					verifier_id=ident,
					requirement_ids=("R1",),
					rule=rule,
				),
				model_proposal=True,
			)
	output = {"$defs": {"number": {"type": "integer"}}, "$ref": "#/$defs/number"}
	schema = candidate_schema(output)
	Draft202012Validator(schema).validate({"output": 1, "completed_requirements": ["R1"]})
	with pytest.raises(ValidationError, match="not of type"):
		Draft202012Validator(schema).validate({"output": "1", "completed_requirements": ["R1"]})


async def parent_binding(service, extra_requirement=False):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
	from axc_agent_engine.plugins.runtime.task_runtime.models import (
		AcceptanceCheck,
		RequirementRef,
		RequirementRevision,
	)

	parent = contract()
	if extra_requirement:
		await RequirementService(service.store, "project").create(
			RequirementRevision(
				scope_id="project",
				requirement_id="R2",
				revision=1,
				source_text="Second requirement",
			)
		)
		parent = parent.model_copy(
			update={
				"requirements": (*parent.requirements, RequirementRef(requirement_id="R2", revision=1)),
				"checks": (
					AcceptanceCheck(check_id="count", verifier_id="test_verifier", requirement_ids=("R1", "R2")),
				),
			}
		)
	await service.submit(parent, "root")
	lease = await service.claim("task", "worker", 1)
	res = resources(service.store)
	prepared = await ContextBuilder(service.store, res.artifacts).build(await service.get("task"), lease)
	await service.attach_context(lease, prepared.manifest)
	return TaskBinding(parent, lease, service, prepared.prompt, artifacts=res.artifacts)


async def child(service, binding, name, accepted=False, unknown=False):
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskResult

	child_contract = contract(name, parent_task_id="task", parent_attempt_id=binding.lease.attempt_id)
	if name == "failed" and len(binding.contract.requirements) > 1:
		child_contract = child_contract.model_copy(
			update={
				"requirements": binding.contract.requirements,
				"checks": binding.contract.checks,
			}
		)
	await service.submit(child_contract, name)
	if unknown:
		lease = await service.claim(name, "worker", 1)
		from axc_agent_engine.plugins.runtime.task_runtime.models import SettlementStatus

		return await service.settle(lease, "Unknown write", SettlementStatus.UNKNOWN)
	if not accepted:
		return await service.cancel(name, 1, "replaced")
	lease = await service.claim(name, "worker", 1)
	prepared = await ContextBuilder(service.store, binding.artifacts).build(await service.get(name), lease)
	await service.attach_context(lease, prepared.manifest)
	result = TaskResult(
		task_id=name,
		attempt_id=lease.attempt_id,
		contract_hash=child_contract.digest,
		output={"count": 1},
		completed_requirements=("R1",),
	)
	await service.submit_result(lease, result)
	await service.begin_verification(lease)
	return await service.finish_verification(
		lease,
		(
			VerificationRecord(
				check_id="count",
				verifier_id="test_verifier",
				contract_hash=child_contract.digest,
				result_hash=result_hash(result),
				passed=True,
				detail="Compared count to 1",
			),
		),
	)


async def test_failed_branch_requires_explicit_immutable_disposition(service):
	binding = await parent_binding(service)
	failed = await child(service, binding, "failed")
	await child(service, binding, "replacement", accepted=True)
	with bind_task(binding):
		tool = ResultTools(binding).tools()[0]
		rejected = await execute_tool(tool, json.loads(response()))
		assert not rejected.success and "failed (cancelled)" in rejected.error
		assert "replace_failed_task" in rejected.error
		proposal = ReplacementProposal(
			failed_task_id="failed", replacement_task_id="replacement", reason="Replaced work"
		)
		apply = lambda tx: replace_branch(tx, binding.lease, proposal)
		disposition = await service.store.transact("project", apply)
		assert await service.store.transact("project", apply) == disposition
		changed = proposal.model_copy(update={"reason": "rewrite history"})
		with pytest.raises(ValueError, match="immutable"):
			await service.store.transact("project", lambda tx: replace_branch(tx, binding.lease, changed))
		assert (await execute_tool(tool, json.loads(response()))).success
	assert await service.get("failed") == failed
	parent = await service.get("task")
	assert parent.attempts[-1].branch_replacements == (disposition,)
	await service.store.transact("project", lambda tx: require_children(tx, parent))


@pytest.mark.parametrize("invalid", ["self", "not_failed", "not_accepted", "coverage", "unknown"])
async def test_invalid_dispositions_never_persist(service, invalid):
	binding = await parent_binding(service, extra_requirement=invalid == "coverage")
	await child(service, binding, "failed", unknown=invalid == "unknown")
	await child(service, binding, "replacement", accepted=True)
	proposal = ReplacementProposal(failed_task_id="failed", replacement_task_id="replacement", reason="Replacement")
	if invalid == "self":
		proposal = proposal.model_copy(update={"failed_task_id": "task"})
	elif invalid == "not_failed":
		proposal = proposal.model_copy(update={"failed_task_id": "replacement"})
	elif invalid == "not_accepted":
		proposal = proposal.model_copy(update={"replacement_task_id": "failed"})
	with pytest.raises(ValueError):
		await service.store.transact("project", lambda tx: replace_branch(tx, binding.lease, proposal))
	assert (await service.get("task")).attempts[-1].branch_replacements == ()


async def test_submission_counter_survives_service_recreation_and_rejects_fourth_call(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
	from axc_agent_engine.plugins.runtime.task_runtime.domain.submissions import count_submission

	binding = await parent_binding(service)
	with bind_task(binding):
		tool = ResultTools(binding).tools()[0]
		for _ in range(3):
			rejected = await execute_tool(tool, {})
			assert not rejected.success and "required" in rejected.error
		fresh = TaskService(service.store, "project")
		assert (await fresh.get("task")).attempts[-1].result_submissions == 3
		with pytest.raises(TaskError, match="retry limit"):
			await fresh.store.transact("project", lambda tx: count_submission(tx, binding.lease))
		assert (await fresh.get("task")).attempts[-1].proposed_result is None
		assert (await fresh.get("task")).attempts[-1].effects == ()


async def test_staged_proposal_and_disposition_history_cannot_be_rewritten(service):
	binding = await parent_binding(service)
	with bind_task(binding):
		tool = ResultTools(binding).tools()[0]
		assert (await execute_tool(tool, json.loads(response()))).success
		with pytest.raises(TaskError, match="already been submitted"):
			await execute_tool(tool, json.loads(response()))

	def rewrite(tx):
		record = tx.task("task")
		attempt = record.attempts[-1].model_copy(update={"proposed_result": None})
		tx.save_task(record.model_copy(update={"attempts": (attempt,), "state_version": record.state_version + 1}))

	with pytest.raises(TaskError, match="immutable"):
		await service.store.transact("project", rewrite)


async def test_terminal_metadata_cannot_submit_results(service):
	from types import SimpleNamespace

	from axc_agent_engine.extensions.events import Event
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
	from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime

	async def stream(*args, **kwargs):
		yield Event.done("summary", metadata={"task_result": json.loads(response())})

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	try:
		await runtime.submit_task(contract(), "root")
		with pytest.raises(TaskError, match="未提交结果"):
			await runtime.execute_task("task")
	finally:
		await runtime.close()


async def test_unknown_writes_still_terminate_submission(service):
	binding = await parent_binding(service)
	with bind_task(binding):
		await binding.begin_write("external_write", {"amount": 1})
		with pytest.raises(TaskError, match="Unsettled tool writes"):
			await execute_tool(ResultTools(binding).tools()[0], json.loads(response()))
	assert (await service.get("task")).attempts[-1].proposed_result is None


async def test_result_store_failures_are_not_model_correction_errors(service, monkeypatch):
	binding = await parent_binding(service)
	tool = ResultTools(binding).tools()[0]
	original = service.store.transact
	calls = 0

	async def unavailable(scope, operation):
		nonlocal calls
		calls += 1
		if calls > 1:
			raise OSError("storage unavailable")
		return await original(scope, operation)

	monkeypatch.setattr(service.store, "transact", unavailable)
	with bind_task(binding), pytest.raises(OSError, match="storage unavailable"):
		await execute_tool(tool, json.loads(response()))


def test_verifier_registration_requires_metadata_and_copies_rule_schema():
	registry = VerifierRegistry()

	async def verifier(request):
		raise AssertionError("Validation does not execute verifiers")

	with pytest.raises(TypeError, match="description.*rule_schema"):
		registry.register_verifier("check", verifier)
	with pytest.raises(ValueError, match="description"):
		registry.register_verifier("check", verifier, description="", rule_schema={})
	schema = {"type": "object", "additionalProperties": False}
	registry.register_verifier("check", verifier, description="Check exact empty rule", rule_schema=schema)
	schema["additionalProperties"] = True
	from axc_agent_engine.plugins.runtime.task_runtime.models import AcceptanceCheck

	with pytest.raises(TaskError, match="Additional properties"):
		registry._validate_check(
			AcceptanceCheck(check_id="c", verifier_id="check", requirement_ids=("R1",), rule={"bad": 1})
		)


def test_embedded_anchor_references_keep_their_local_meaning():
	schema = candidate_schema({"$defs": {"value": {"$anchor": "value", "type": "integer"}}, "$ref": "#value"})
	Draft202012Validator(schema).validate({"output": 1, "completed_requirements": ["R1"]})
	with pytest.raises(ValidationError):
		Draft202012Validator(schema).validate({"output": "1", "completed_requirements": ["R1"]})


@pytest.mark.parametrize("por_mode", ["auto", "por_first"])
async def test_actual_model_replaces_failed_child_and_parent_passes_independent_acceptance(service, tmp_path, por_mode):
	from tests.plugins.test_collaboration_plugin import proposal
	from tests.tasks.test_information_flow import call, load_model, make_engine

	def delegate(name):
		args = proposal(name)
		args["agent_name"] = name
		return call("delegate_task", args)

	model = SequenceLLMProvider(
		[
			delegate("bad"),
			call("wait_task", {"task_id": "bad"}),
			candidate_response(response()),
			delegate("good"),
			call("wait_task", {"task_id": "good"}),
			call(
				"replace_failed_task",
				{"failed_task_id": "bad", "replacement_task_id": "good", "reason": "Corrected count"},
			),
			candidate_response(response()),
		]
	)
	if por_mode == "por_first":
		from tests.engine.test_engine_task_lifecycle import _response

		bad = {**proposal("bad"), "agent_name": "bad"}
		model.responses[:2] = [_response(json.dumps({"tasks": [bad]}))]
	engine = make_engine(resources(service.store))
	try:
		for name, provider in (
			("worker", model),
			("bad", SequenceLLMProvider([candidate_response(response(2))])),
			("good", SequenceLLMProvider([candidate_response(response())])),
		):
			await load_model(
				engine, tmp_path / f"{name}.yaml", name, provider, por_mode if name == "worker" else "auto"
			)
		await engine.capabilities.require(TASKS).submit_task(contract(), "root")
		result = await engine.capabilities.require(TASKS).execute_task("task")
		assert result.status == TaskStatus.ACCEPTED
		assert result.attempts[-1].result_submissions == 2
		assert (await engine.capabilities.require(TASKS).get_task("bad")).status == TaskStatus.FAILED
		assert (await engine.capabilities.require(TASKS).get_task("good")).status == TaskStatus.ACCEPTED
		assert "replace_failed_task" in model.calls[2 if por_mode == "por_first" else 3][-1]["content"]
		assert "replacement_result_hash" in str(model.calls[-1])
		assert result.attempts[-1].verifications[0].passed
		replacement: BranchReplacement = result.attempts[-1].branch_replacements[0]
		assert replacement.failed_task_id == "bad" and replacement.replacement_task_id == "good"
	finally:
		await engine.close()


async def test_store_rejects_disposition_rewrite_and_submission_counter_rollback(service):
	binding = await parent_binding(service)
	await child(service, binding, "failed")
	await child(service, binding, "replacement", accepted=True)
	proposal = ReplacementProposal(failed_task_id="failed", replacement_task_id="replacement", reason="Correct work")
	await service.store.transact("project", lambda tx: replace_branch(tx, binding.lease, proposal))
	with bind_task(binding):
		assert not (await execute_tool(ResultTools(binding).tools()[0], {})).success
	for update, message in (
		({"branch_replacements": ()}, "dispositions are immutable"),
		({"result_submissions": 0}, "count cannot decrease"),
	):

		def rewrite(tx, update=update):
			record = tx.task("task")
			attempt = record.attempts[-1].model_copy(update=update)
			tx.save_task(record.model_copy(update={"attempts": (attempt,), "state_version": record.state_version + 1}))

		with pytest.raises(TaskError, match=message):
			await service.store.transact("project", rewrite)


async def test_stage_requires_a_counted_call_and_cannot_replace_existing_proposal(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.submissions import stage_result
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskResult

	binding = await parent_binding(service)
	result = TaskResult(
		task_id="task",
		attempt_id=binding.lease.attempt_id,
		contract_hash=binding.contract.digest,
		output={"count": 1},
		completed_requirements=("R1",),
	)
	with pytest.raises(TaskError, match="retry limit"):
		await service.store.transact("project", lambda tx: stage_result(tx, binding.lease, result))
	with bind_task(binding):
		assert (await execute_tool(ResultTools(binding).tools()[0], json.loads(response()))).success
	with pytest.raises(TaskError, match="already been submitted"):
		await service.store.transact("project", lambda tx: stage_result(tx, binding.lease, result))
	proposal = ReplacementProposal(failed_task_id="absent", replacement_task_id="absent", reason="Too late")
	with pytest.raises(TaskError, match="already submitted"):
		await service.store.transact("project", lambda tx: replace_branch(tx, binding.lease, proposal))


@pytest.mark.parametrize("raw", ["[]", "null", "42", "not JSON", "```json\n{}\n```"])
async def test_malformed_tool_arguments_are_rejected_and_can_be_corrected(service, tmp_path, raw):
	invalid = _response(
		tool_calls=[
			{
				"id": "bad",
				"type": "function",
				"function": {
					"name": "submit_task_result",
					"arguments": raw,
				},
			}
		]
	)
	engine, model = await task_engine(service, tmp_path, [invalid, candidate_response(response())])
	try:
		result = await engine.capabilities.require(TASKS).execute_task("task")
		assert result.status == TaskStatus.ACCEPTED
		assert result.attempts[-1].result_submissions == 2
		assert result.attempts[-1].effects == ()
		error = model.calls[1][-1]["content"]
		assert "JSON object" in error or "Expecting value" in error
	finally:
		await engine.close()
