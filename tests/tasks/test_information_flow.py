"""Inspect actual provider requests across accepted task dependencies. 检查已验收任务依赖的实际模型请求。"""

import asyncio
import base64
import hashlib
import json
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from axc_agent_engine.extensions.agent_ports import Host
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMResponse
from axc_agent_engine.host import (
	CollaborationPlugin,
	Constraint,
	TaskContract,
	TaskExecutionError,
	TaskResources,
	TaskStore,
	VerificationInput,
	VerificationRecord,
	VerifierRegistry,
	result_hash,
	task_runtime_plugin,
)
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, TaskStatus
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.host import host_engine
from tests.plugins.test_collaboration_plugin import proposal
from tests.task_fixtures import candidate_response, contract
from tests.tasks.test_runtime import resources

SOURCE = "计数必须为 1；禁止网络请求。限制与验收不可省略。" * 100
LIMIT = Constraint(constraint_id="offline", text="禁止网络请求")


def work(task_id: str) -> TaskContract:
	data = contract(task_id, constraints=(LIMIT,)).model_dump(mode="json")
	data["agent_name"] = task_id
	data["output_schema"]["properties"]["state"] = {"const": "done"}
	return TaskContract.model_validate_json(json.dumps(data))


def delegate(task_id: str, dependencies: tuple[str, ...] = ()) -> LLMResponse:
	args = proposal(task_id)
	args.update(agent_name=task_id, dependencies=list(dependencies), output_schema=work(task_id).output_schema)
	return call("delegate_task", args)


def call(name: str, args: dict) -> LLMResponse:
	return _response(
		tool_calls=[
			{"id": name + str(args.get("task_id", "")), "function": {"name": name, "arguments": json.dumps(args)}}
		]
	)


def done() -> LLMResponse:
	return candidate_response(json.dumps({"output": {"count": 1, "state": "done"}, "completed_requirements": ["R1"]}))


class ArtifactModel(SequenceLLMProvider):
	def __init__(self) -> None:
		super().__init__([call("publish_task_artifact", {"content": "count=1", "media_type": "text/plain"})])

	async def chat(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		if not self.calls:
			return await super().chat(messages, tools, **kwargs)
		self.calls.append(deepcopy(messages))
		ref = json.loads(
			next(
				m["content"]
				for m in reversed(messages)
				if m["role"] == "tool" and m.get("name") == "publish_task_artifact"
			)
		)
		candidate = json.loads(done().message.tool_calls[0]["function"]["arguments"])
		candidate["artifacts"] = [ref]
		return candidate_response(json.dumps(candidate))


async def verify(request: VerificationInput) -> VerificationRecord:
	candidate = request.record.attempts[-1].result
	assert candidate is not None
	assert current_binding() is None
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(candidate),
		passed=candidate.output == {"count": 1, "state": "done"},
		evidence=candidate.artifacts,
		detail="仅验证 count=1 与 state=done；禁止网络由宿主另行验证。",
	)


def models() -> dict[str, SequenceLLMProvider]:
	return {
		"lead": SequenceLLMProvider([delegate("planner"), call("wait_task", {"task_id": "planner"}), done()]),
		"planner": SequenceLLMProvider(
			[
				delegate("coder"),
				call("wait_task", {"task_id": "coder"}),
				delegate("auditor", ("coder",)),
				call("wait_task", {"task_id": "auditor"}),
				done(),
			]
		),
		"coder": ArtifactModel(),
		"auditor": SequenceLLMProvider([done()]),
	}


async def load_model(engine: Host, path: Path, name: str, model: SequenceLLMProvider, por_mode: str = "auto") -> None:
	path.write_text(f"""name: {name}
runtime:
  max_rounds: 10
  allowed_capabilities: [agent_call]
plugins:
  por:
    enabled: true
    mode: {por_mode}
  collaboration:
    enabled: true
  compress:
    enabled: true
    summary:
      enabled: false
    recall:
      enabled: false
    context_window:
      max_input_tokens: 24000
      reserve_output_tokens: 1000
""")
	await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))


def make_engine(task_resources: TaskResources) -> Host:
	registry = PluginRegistry()
	from axc_agent_engine.host import PORPlugin, ReActPlugin

	registry.register_plugins([ReActPlugin, PORPlugin])
	registry.register_plugin(CollaborationPlugin)
	registry.register_plugin(CompressPlugin)
	return host_engine(runtime_plugins=(task_runtime_plugin(task_resources),), plugin_registry=registry)


@pytest.fixture
async def flow(store: TaskStore, tmp_path: Path) -> AsyncIterator[tuple[Host, dict, TaskResources]]:
	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	res = replace(resources(store), verifiers=verifiers)
	engine, providers = make_engine(res), models()
	for name, model in providers.items():
		await load_model(engine, tmp_path / f"{name}.yaml", name, model)
	await engine.capabilities.require(TASKS).requirements.create(
		RequirementRevision(
			scope_id="project", requirement_id="R1", revision=1, source_text=SOURCE, constraints=(LIMIT,)
		)
	)
	try:
		yield engine, providers, res
	finally:
		await engine.close()


def prompt_body(messages: list[dict]) -> tuple[str, dict]:
	prompt = next(m["content"] for m in messages if m["role"] == "user" and '"candidate_schema"' in m["content"])
	return prompt, decode_context(json.loads(prompt.split("\n", 1)[1]))


def assert_evidence(engine_records: dict, messages: list[dict]) -> None:
	prompt, body = prompt_body(messages)
	coder, auditor = engine_records["coder"], engine_records["auditor"]
	dependency = body["dependencies"][0]
	assert dependency["status"] == "accepted"
	assert dependency["candidate"]["output"]["state"] == "done"
	assert dependency["attempt_id"] == coder.attempts[-1].attempt_id
	assert dependency["contract_hash"] == coder.contract.digest
	assert dependency["result_hash"] == result_hash(coder.attempts[-1].result)
	assert dependency["verifications"] == [v.model_dump(mode="json") for v in coder.attempts[-1].verifications]
	assert dependency["verifications"][0]["passed"] is True
	assert "另行验证" in dependency["verifications"][0]["detail"]
	assert dependency["requirements"] == [r.model_dump(mode="json") for r in coder.contract.requirements]
	assert dependency["requirement_sources"][0]["source_text"] == SOURCE
	assert dependency["requirement_sources"][0]["revision"] == 1
	assert body["requirements"][0]["source_text"] == SOURCE
	assert body["contract"]["constraints"][0]["text"] == LIMIT.text
	ref = coder.attempts[-1].result.artifacts[0].model_dump(mode="json")
	assert dependency["candidate"]["artifacts"] == [ref]
	assert dependency["verifications"][0]["evidence"] == [ref]
	assert body["inputs"] == [{"reference": ref, "base64": base64.b64encode(b"count=1").decode()}]
	manifest = auditor.attempts[-1].manifest
	assert manifest.dependency_contexts == (content_hash(dependency),)
	assert manifest.prompt_bytes == len(prompt.encode("utf-8"))
	assert manifest.prompt_hash == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
	assert not {"worker_id", "lease_until", "fence", "workspace"} & dependency.keys()


async def test_nested_dependency_evidence_survives_real_compression(
	flow: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
	engine, providers, _ = flow
	original = CompressPlugin.transform_messages
	compressed: list[bool] = []

	async def with_history(
		self: CompressPlugin, messages: list[dict], ctx: Any, current_message: str = ""
	) -> list[dict]:
		history = [
			{"role": "user", "content": "OBSOLETE_HISTORY" * 10000, "round": 0},
			{"role": "assistant", "content": "obsolete", "round": 0},
		]
		result = await original(self, history + messages, ctx, current_message)
		compressed.append("OBSOLETE_HISTORY" not in str(result))
		return result

	monkeypatch.setattr(CompressPlugin, "transform_messages", with_history)
	await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
	assert (
		await asyncio.wait_for(engine.capabilities.require(TASKS).execute_task("lead"), 10)
	).status == TaskStatus.ACCEPTED
	records = {name: await engine.capabilities.require(TASKS).get_task(name) for name in providers}
	assert records["coder"].contract.parent_task_id == "planner"
	assert records["planner"].contract.parent_task_id == "lead"
	assert_evidence(records, providers["auditor"].calls[0])
	assert compressed and all(compressed)
	for provider in providers.values():
		for messages in provider.calls:
			assert "worker_id" not in str(messages) and "lease_until" not in str(messages)
			_, body = prompt_body(messages)
			ref_schema = body["protocol"]["candidate_schema"]["$defs"]["ArtifactRef"]
			assert {"producer_task_id", "producer_attempt_id", "content_hash", "size", "artifact_id"} <= set(
				ref_schema["required"]
			)


async def test_restart_and_idempotent_submission_preserve_dependency_identity(flow: tuple, tmp_path: Path) -> None:
	from axc_agent_engine.host import SQLiteTaskStore

	engine, providers, res = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer-key")
	coder = await engine.capabilities.require(TASKS).execute_task("coder")
	consumer = work("auditor").model_copy(update={"dependencies": ("coder",)})
	await engine.capabilities.require(TASKS).submit_task(consumer, "consumer-key")
	await engine.close()
	if isinstance(res.store, SQLiteTaskStore):
		res = replace(res, store=SQLiteTaskStore(res.store.path))
	restarted = make_engine(res)
	model = SequenceLLMProvider([done()])
	await load_model(restarted, tmp_path / "restarted.yaml", "auditor", model)
	try:
		assert (await restarted.capabilities.require(TASKS).submit_task(consumer, "consumer-key")).contract == consumer
		auditor = await restarted.capabilities.require(TASKS).execute_task("auditor")
		assert_evidence({"coder": coder, "auditor": auditor}, model.calls[0])
		assert (await restarted.capabilities.require(TASKS).execute_task("auditor")) == auditor
		assert len(model.calls) == 1 and len(providers["coder"].calls) == 2
		assert len(await restarted.capabilities.require(TASKS).service.list_tasks()) == 2
	finally:
		await restarted.close()


async def test_revision_during_running_consumer_stops_next_model_request(flow: tuple) -> None:
	from axc_agent_engine.host import TaskError

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	original = providers["auditor"].chat

	async def change_revision(messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		await original(messages, tools, **kwargs)
		current = await engine.capabilities.require(TASKS).requirements.get_latest("R1")
		await engine.capabilities.require(TASKS).requirements.revise(
			current.model_copy(update={"revision": 2}), expected_revision=1
		)
		return call("agent_list", {})

	providers["auditor"].chat = change_revision
	try:
		await engine.capabilities.require(TASKS).execute_task("auditor")
	except (TaskError, TaskExecutionError):
		pass
	assert len(providers["auditor"].calls) == 1
	assert (await engine.capabilities.require(TASKS).get_task("auditor")).status != TaskStatus.ACCEPTED
	_, body = prompt_body(providers["auditor"].calls[0])
	assert body["dependencies"][0]["requirements"][0]["revision"] == 1
	with pytest.raises(TaskError, match="outdated"):
		await engine.capabilities.require(TASKS).submit_task(
			work("auditor").model_copy(update={"task_id": "late"}), "late"
		)


@pytest.mark.parametrize("mode", ["failed", "unknown", "unfulfilled"])
async def test_parent_cannot_hide_unsatisfied_child_in_summary(flow: tuple, mode: str) -> None:
	from axc_agent_engine.host import TaskError

	engine, providers, _ = flow
	providers["planner"].responses = [done()]
	if mode == "failed":
		providers["planner"].responses = [
			candidate_response('{"output":{"count":2,"state":"done"},"completed_requirements":["R1"]}')
		]
	elif mode == "unfulfilled":
		providers["planner"].responses = [
			candidate_response(
				'{"output":{"count":1,"state":"done"},"completed_requirements":[],"unfulfilled_requirements":["R1"]}'
			)
		]
	else:
		original = providers["planner"].chat

		async def broken(messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
			await original(messages, tools, **kwargs)
			raise OSError("unknown provider outcome")

		providers["planner"].chat = broken
	await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
	with pytest.raises((TaskError, TaskExecutionError, OSError)):
		await engine.capabilities.require(TASKS).execute_task("lead")
	assert (await engine.capabilities.require(TASKS).get_task("lead")).status != TaskStatus.ACCEPTED
	child = await engine.capabilities.require(TASKS).get_task("planner")
	assert child.status == (TaskStatus.BLOCKED if mode == "unknown" else TaskStatus.FAILED)
	if mode != "unknown":
		assert len(providers["lead"].calls) == 5
		assert "replace_failed_task" in providers["lead"].calls[-1][-1]["content"]
		observed = next(json.loads(m["content"]) for m in reversed(providers["lead"].calls[2]) if m["role"] == "tool")
		assert observed["status"] == "failed"
		assert observed["attempts"][-1]["verifications"]


async def test_dependency_evidence_counts_toward_budget_before_model_call(flow: tuple) -> None:
	from axc_agent_engine.host import TaskError, TaskErrorCode

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	original = work("auditor").model_copy(update={"dependencies": ("coder",)})
	measurement = original.model_copy(update={"task_id": "measure"})
	await engine.capabilities.require(TASKS).submit_task(measurement, "measurement")
	lease = await engine.capabilities.require(TASKS).service.claim("measure", "test-worker", 1)
	prepared = await engine.capabilities.require(TASKS)._context.build(
		await engine.capabilities.require(TASKS).get_task("measure"), lease
	)
	body = decode_context(json.loads(prepared.prompt.split("\n", 1)[1]))
	evidence_bytes = len(json.dumps(body["dependencies"][0]["verifications"]).encode("utf-8"))
	budget = prepared.manifest.prompt_bytes - evidence_bytes // 2
	policy = original.policy.model_copy(update={"required_input_bytes": budget})
	await engine.capabilities.require(TASKS).submit_task(original.model_copy(update={"policy": policy}), "consumer")
	with pytest.raises(TaskError) as failure:
		await engine.capabilities.require(TASKS).execute_task("auditor")
	assert failure.value.code == TaskErrorCode.REQUIRED_INPUT_OVERFLOW
	assert providers["auditor"].calls == []


async def test_changed_dependency_evidence_is_rejected_before_actual_request(
	flow: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
	from axc_agent_engine.host import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.domain.context import PreparedTask

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	original = engine.capabilities.require(TASKS)._context.build

	async def omit(record: Any, lease: Any) -> PreparedTask:
		prepared = await original(record, lease)
		return PreparedTask(prepared.prompt, prepared.manifest.model_copy(update={"dependency_contexts": ()}))

	monkeypatch.setattr(engine.capabilities.require(TASKS)._context, "build", omit)
	with pytest.raises(TaskError, match="dependency evidence"):
		await engine.capabilities.require(TASKS).execute_task("auditor")
	assert providers["auditor"].calls == []


@pytest.mark.parametrize("field", ["status", "verifications", "inputs", "protocol"])
async def test_compression_cannot_remove_required_evidence(
	flow: tuple, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
	from axc_agent_engine.host import TaskError

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	original = CompressPlugin.transform_messages

	async def remove(self: CompressPlugin, messages: list[dict], ctx: Any, current_message: str = "") -> list[dict]:
		result = await original(self, messages, ctx, current_message)
		prompt, body = prompt_body(result)
		if field in {"inputs", "protocol"}:
			del body[field]
		else:
			del body["dependencies"][0][field]
		return [
			{**m, "content": prompt.split("\n", 1)[0] + "\n" + json.dumps(body)} if m.get("content") == prompt else m
			for m in result
		]

	monkeypatch.setattr(CompressPlugin, "transform_messages", remove)
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	with pytest.raises(TaskError, match="removed or changed"):
		await engine.capabilities.require(TASKS).execute_task("auditor")
	assert providers["auditor"].calls == []


async def test_same_content_from_different_producers_keeps_both_references(flow: tuple, tmp_path: Path) -> None:
	engine, providers, _ = flow
	second = ArtifactModel()
	await load_model(engine, tmp_path / "coder2.yaml", "coder2", second)
	for name in ("coder", "coder2"):
		await engine.capabilities.require(TASKS).submit_task(work(name), name)
		await engine.capabilities.require(TASKS).execute_task(name)
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder", "coder2")}), "consumer"
	)
	await engine.capabilities.require(TASKS).execute_task("auditor")
	_, body = prompt_body(providers["auditor"].calls[0])
	refs = [item["reference"] for item in body["inputs"]]
	assert len(refs) == 2
	assert refs[0]["content_hash"] == refs[1]["content_hash"]
	assert refs[0]["artifact_id"] != refs[1]["artifact_id"]
	assert {ref["producer_task_id"] for ref in refs} == {"coder", "coder2"}
	assert len({ref["producer_attempt_id"] for ref in refs}) == 2


@pytest.mark.parametrize("mutation", ["id_only", "producer", "hash"])
async def test_shortened_or_forged_artifact_output_is_not_accepted(flow: tuple, mutation: str) -> None:
	from axc_agent_engine.host import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError

	engine, providers, _ = flow
	original = providers["coder"].chat

	async def forge(messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		response = await original(messages, tools, **kwargs)
		if response.message.tool_calls[0]["function"]["name"] != "submit_task_result":
			return response
		candidate = json.loads(response.message.tool_calls[0]["function"]["arguments"])
		ref = candidate["artifacts"][0]
		if mutation == "id_only":
			candidate["artifacts"] = [ref["artifact_id"]]
		elif mutation == "producer":
			ref["producer_attempt_id"] = "another-producer"
		else:
			ref["content_hash"] = "0" * 64
		return candidate_response(json.dumps(candidate))

	providers["coder"].chat = forge
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	with pytest.raises((TaskError, InvalidTaskError, TaskExecutionError)):
		await engine.capabilities.require(TASKS).execute_task("coder")
	assert (await engine.capabilities.require(TASKS).get_task("coder")).status != TaskStatus.ACCEPTED
	assert len(providers["coder"].calls) == (4 if mutation == "id_only" else 2)


async def test_duplicate_inherited_constraints_are_rejected_without_child_execution(flow: tuple) -> None:
	from axc_agent_engine.host import TaskError

	engine, providers, _ = flow
	args = proposal("planner")
	args.update(agent_name="planner", additional_constraints=[LIMIT.model_dump(mode="json")])
	providers["lead"].responses = [call("delegate_task", args)]
	await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
	with pytest.raises(TaskError, match="Duplicate constraint IDs"):
		await engine.capabilities.require(TASKS).execute_task("lead")
	assert providers["planner"].calls == []
	assert [r.contract.task_id for r in await engine.capabilities.require(TASKS).service.list_tasks()] == ["lead"]


async def test_task_tool_schema_distinguishes_inheritance_and_full_references(flow: tuple) -> None:
	from axc_agent_engine.plugins.runtime.task_runtime.proposals import Delegation

	engine, providers, _ = flow
	captured: list[dict] = []

	async def receive(messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		captured.extend(tools or [])
		return done()

	providers["lead"].chat = receive
	await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
	await engine.capabilities.require(TASKS).execute_task("lead")
	schema = next(t["function"]["parameters"] for t in captured if t["function"]["name"] == "delegate_task")
	assert schema == engine.capabilities.require(TASKS).resources.verifiers._parameter_schema(
		Delegation.model_json_schema()
	)
	properties = schema["properties"]
	assert "additional_constraints" in properties and "constraints" not in properties
	assert "inherited" in properties["additional_constraints"]["description"]
	assert "subordinate" in properties["objective"]["description"]
	assert "parent_task_id" not in properties and "scope_id" not in properties
	assert properties["inputs"]["items"]["$ref"] == "#/$defs/ArtifactRef"


async def test_dependency_and_tool_views_exclude_internal_execution_credentials(flow: tuple) -> None:
	from axc_agent_engine.host import WorkspaceRecord
	from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")

	def private_metadata(tx: TaskTransaction) -> None:
		record = tx.task("coder")
		attempt = record.attempts[-1].model_copy(
			update={
				"worker_id": "PRIVATE_WORKER_TOKEN",
				"fence": 987654321,
				"workspace": WorkspaceRecord(root="/private/host/secret-root", base_revision="host-private"),
			}
		)
		tx.save_task(record.model_copy(update={"attempts": (attempt,), "state_version": record.state_version + 1}))

	await engine.capabilities.require(TASKS).service.store.transact("project", private_metadata)
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	await engine.capabilities.require(TASKS).execute_task("auditor")
	from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import task_observation

	observed = task_observation(await engine.capabilities.require(TASKS).get_task("coder"))
	text = json.dumps([providers["auditor"].calls[0], observed])
	for secret in ("PRIVATE_WORKER_TOKEN", "/private/host/secret-root", "host-private", "987654321", "lease_until"):
		assert secret not in text
	assert observed["attempts"][-1]["verifications"][0]["passed"] is True


async def test_foreign_scope_cannot_supply_dependency_context(flow: tuple) -> None:
	from axc_agent_engine.host import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService

	engine, providers, res = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	lease = await engine.capabilities.require(TASKS).service.claim("auditor", "test-worker", 1)
	record = await engine.capabilities.require(TASKS).get_task("auditor")
	with pytest.raises(TaskError):
		await TaskService(res.store, "other").get("coder")
	foreign = record.model_copy(update={"contract": record.contract.model_copy(update={"scope_id": "other"})})
	with pytest.raises(TaskError, match="another task contract"):
		await engine.capabilities.require(TASKS)._context.build(foreign, lease)
	with pytest.raises(TaskError):
		await engine.capabilities.require(TASKS)._context.build(record, lease.model_copy(update={"scope_id": "other"}))
	assert providers["auditor"].calls == []


async def test_independent_verifier_artifact_reaches_downstream_request(flow: tuple) -> None:
	from axc_agent_engine.host import TaskLease
	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference

	engine, providers, res = flow

	async def with_report(request: VerificationInput) -> VerificationRecord:
		check = await verify(request)
		attempt = request.record.attempts[-1]
		lease = TaskLease(
			scope_id="project",
			task_id="coder",
			attempt_id=attempt.attempt_id,
			worker_id=attempt.worker_id,
			fence=attempt.fence,
		)
		payload = "计数已检查；网络限制未检查。".encode()
		ref = artifact_reference(lease, payload, "text/plain")
		await res.artifacts.put(ref, payload)
		return check.model_copy(update={"evidence": (ref,)})

	res.verifiers.register_verifier(
		"independent_report",
		with_report,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	coder_contract = work("coder")
	checks = tuple(check.model_copy(update={"verifier_id": "independent_report"}) for check in coder_contract.checks)
	await engine.capabilities.require(TASKS).submit_task(
		coder_contract.model_copy(update={"checks": checks}), "producer"
	)
	coder = await engine.capabilities.require(TASKS).execute_task("coder")
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	await engine.capabilities.require(TASKS).execute_task("auditor")
	_, body = prompt_body(providers["auditor"].calls[0])
	report = coder.attempts[-1].verifications[0].evidence[0]
	assert report not in coder.attempts[-1].result.artifacts
	assert body["dependencies"][0]["verifications"][0]["evidence"] == [report.model_dump(mode="json")]
	payload = next(item["base64"] for item in body["inputs"] if item["reference"]["artifact_id"] == report.artifact_id)
	assert base64.b64decode(payload).decode("utf-8") == "计数已检查；网络限制未检查。"


async def test_dependency_source_is_preserved_when_consumer_has_different_requirements(flow: tuple) -> None:
	from axc_agent_engine.host import AcceptanceCheck, RequirementRef

	engine, providers, _ = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")
	await engine.capabilities.require(TASKS).requirements.create(
		RequirementRevision(
			scope_id="project", requirement_id="R2", revision=1, source_text="核对上游实际验证范围，不扩大结论。"
		)
	)
	consumer = work("auditor").model_copy(
		update={
			"requirements": (RequirementRef(requirement_id="R2", revision=1),),
			"dependencies": ("coder",),
			"checks": (AcceptanceCheck(check_id="audit", verifier_id="test_verifier", requirement_ids=("R2",)),),
		}
	)
	providers["auditor"].responses = [
		candidate_response(done().message.tool_calls[0]["function"]["arguments"].replace('"R1"', '"R2"'))
	]
	await engine.capabilities.require(TASKS).submit_task(consumer, "consumer")
	await engine.capabilities.require(TASKS).execute_task("auditor")
	_, body = prompt_body(providers["auditor"].calls[0])
	assert body["requirements"][0]["requirement_id"] == "R2"
	assert body["dependencies"][0]["requirement_sources"][0]["source_text"] == SOURCE
	assert body["dependencies"][0]["requirement_sources"][0]["requirement_id"] == "R1"


async def test_accepted_dependency_without_source_snapshot_cannot_reach_model(flow: tuple) -> None:
	from axc_agent_engine.host import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

	engine, providers, res = flow
	await engine.capabilities.require(TASKS).submit_task(work("coder"), "producer")
	await engine.capabilities.require(TASKS).execute_task("coder")

	def lose_snapshot(tx: TaskTransaction) -> None:
		record = tx.task("coder")
		attempt = record.attempts[-1].model_copy(update={"manifest": None})
		tx.save_task(record.model_copy(update={"attempts": (attempt,), "state_version": record.state_version + 1}))

	await res.store.transact("project", lose_snapshot)
	await engine.capabilities.require(TASKS).submit_task(
		work("auditor").model_copy(update={"dependencies": ("coder",)}), "consumer"
	)
	with pytest.raises(TaskError, match="recorded requirement sources"):
		await engine.capabilities.require(TASKS).execute_task("auditor")
	assert providers["auditor"].calls == []


async def verify_summary(request: VerificationInput) -> VerificationRecord:
	candidate = request.record.attempts[-1].result
	assert candidate is not None and isinstance(candidate.output, dict)
	limitations = [item.text for item in request.record.contract.constraints]
	passed = candidate.output.get("count") == 1 and candidate.output.get("limitations") == limitations
	assert request.related_tasks and all(item.status == TaskStatus.ACCEPTED for item in request.related_tasks)
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(candidate),
		passed=passed,
		detail="宿主检查汇总是否保留明确限制；不推断任意自然语言冲突。",
	)


@pytest.mark.parametrize("preserve_limitations", [False, True])
async def test_host_verifier_rejects_summary_that_omits_limitations(flow: tuple, preserve_limitations: bool) -> None:
	engine, providers, res = flow
	res.verifiers.register_verifier(
		"summary_verifier",
		verify_summary,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	providers["planner"].responses = [done()]
	candidate = json.loads(done().message.tool_calls[0]["function"]["arguments"])
	if preserve_limitations:
		candidate["output"]["limitations"] = [LIMIT.text]
	providers["lead"].responses[-1] = candidate_response(json.dumps(candidate))
	root = work("lead")
	schema = deepcopy(root.output_schema)
	schema["properties"]["limitations"] = {"type": "array", "items": {"type": "string"}}
	checks = tuple(check.model_copy(update={"verifier_id": "summary_verifier"}) for check in root.checks)
	await engine.capabilities.require(TASKS).submit_task(
		root.model_copy(update={"checks": checks, "output_schema": schema}), "root"
	)
	record = await engine.capabilities.require(TASKS).execute_task("lead")
	assert (record.status == TaskStatus.ACCEPTED) is preserve_limitations
	assert record.attempts[-1].verifications[0].passed is preserve_limitations
	assert (await engine.capabilities.require(TASKS).get_task("planner")).status == TaskStatus.ACCEPTED
	_, body = prompt_body(providers["lead"].calls[-1])
	assert body["contract"]["constraints"][0]["text"] == LIMIT.text
