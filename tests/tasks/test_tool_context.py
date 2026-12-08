"""Lossless receipts in actual compressed model requests. 实际压缩模型请求中的无损回执。"""

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import yaml

from axc_agent_engine.extensions.agent_ports import Host
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMResponse
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugin_support.context_budget import message_tokens
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from axc_agent_engine.plugins.runtime.session_runtime.messages import MessageStore
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import TASK_PROMPT_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
from axc_agent_engine.plugins.runtime.task_runtime.domain.tool_context import PERSISTENT_TOOL_RESULTS_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskStore
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerificationInput, VerifierRegistry, result_hash
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.manifests import behavior_manifest
from tests.models import TextProvider
from tests.task_fixtures import candidate_response
from tests.tasks.test_information_flow import call, delegate, done, make_engine, work
from tests.tasks.test_runtime import resources
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool

COMPRESS = {
	"recent_window": {"rounds": 1},
	"context_window": {"max_input_tokens": 6500, "reserve_output_tokens": 2000},
	"summary": {"enabled": True, "after_rounds": 1},
	"tool_summary": {"enabled": True, "max_chars": 600, "keep": 1},
	"durable_tools": {"keep": 1},
	"recall": {"enabled": False},
}


def receipts(messages: list[dict]) -> list[dict]:
	values = []
	documents = {}
	for message in messages:
		if message.get("content", "").startswith(TASK_PROMPT_PREFIX):
			documents["task_context"] = decode_context(json.loads(message["content"].split("\n", 1)[1]))
	for message in messages:
		text = message.get("content", "")
		if text.startswith(PERSISTENT_TOOL_RESULTS_PREFIX):
			values.extend(
				item["value"] for item in decode_context(json.loads(text.split("\n", 1)[1]), documents)["records"]
			)
	return values


class PublishingModel(SequenceLLMProvider):
	def __init__(self, count: int) -> None:
		super().__init__([])
		self.count = count
		self.references: list[dict] = []

	async def chat(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		self.calls.append(deepcopy(messages))
		assert sum(message_tokens(message) for message in messages) <= 4500
		body = decode_context(json.loads(next(m["content"] for m in messages if m["role"] == "user").split("\n", 1)[1]))
		assert body["protocol"]["result_submission"]["tool"] == "submit_task_result"
		assert "accepted_children_of_current_attempt" in body["protocol"]["authority"]["artifact_sources"]
		assert receipts(messages) == self.references
		if len(self.references) < self.count:
			payload = f"count={len(self.references)}".encode()
			ref = artifact_reference(current_binding().lease, payload, "text/plain")
			self.references.append(ref.model_dump(mode="json"))
			return call("publish_task_artifact", {"content": payload.decode(), "media_type": "text/plain"})
		candidate = json.loads(done().message.tool_calls[0]["function"]["arguments"])
		candidate["artifacts"] = self.references
		return candidate_response(canonical_json(candidate))


class ForwardingModel(SequenceLLMProvider):
	async def chat(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> LLMResponse:
		if self.index < len(self.responses):
			return await super().chat(messages, tools, **kwargs)
		self.calls.append(deepcopy(messages))
		child = receipts(messages)[0]
		assert child["status"] == "accepted"
		assert child["attempts"][-1]["verifications"][0]["passed"] is True
		candidate = json.loads(done().message.tool_calls[0]["function"]["arguments"])
		candidate["artifacts"] = child["attempts"][-1]["result"]["artifacts"]
		return candidate_response(canonical_json(candidate))


async def verify_artifacts(request: VerificationInput) -> VerificationRecord:
	result = request.record.attempts[-1].result
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=len(result.artifacts) == 14 and all(ref.producer_task_id == "coder" for ref in result.artifacts),
		evidence=result.artifacts,
		detail="Checked artifact count and provenance; business semantics are not assessed. 核对数量与来源，不评价业务语义。",
	)


async def load_compressed(
	engine: Host, path: Path, name: str, provider: SequenceLLMProvider, utility: SequenceLLMProvider
) -> None:
	path.write_text(
		yaml.safe_dump(
			{
				"name": name,
				"runtime": {"max_rounds": 20, "allowed_capabilities": ["agent_call"]},
				"plugins": {
					"react": {"enabled": True},
					"collaboration": {"enabled": True},
					"compress": {
						"enabled": True,
						**COMPRESS,
						"context_window": {"max_input_tokens": 12000, "reserve_output_tokens": 2000},
					},
				},
			}
		)
	)
	await engine.load_agent_template(str(path)).instantiate(
		models=AgentModels(default=provider, utility=TextProvider(utility.ask))
	)


async def test_many_artifacts_survive_summaries_and_parent_forwarding(store: TaskStore, tmp_path: Path) -> None:
	registry = VerifierRegistry()
	registry.register_verifier(
		"test_verifier",
		verify_artifacts,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	engine = make_engine(replace(resources(store), verifiers=registry))
	utility = SequenceLLMProvider([_response("摘要不包含任何引用")])
	utility.ask = AsyncMock(return_value="摘要不包含任何引用")
	providers = {
		"lead": ForwardingModel([delegate("planner"), call("wait_task", {"task_id": "planner"})]),
		"planner": ForwardingModel([delegate("coder"), call("wait_task", {"task_id": "coder"})]),
		"coder": PublishingModel(14),
	}
	try:
		for name, provider in providers.items():
			await load_compressed(engine, tmp_path / f"{name}.yaml", name, provider, utility)
		await engine.capabilities.require(TASKS).requirements.create(
			RequirementRevision(scope_id="project", requirement_id="R1", revision=1, source_text="计数必须为 1。")
		)
		await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
		root = await engine.capabilities.require(TASKS).execute_task("lead")
		assert root.status == "accepted"
		assert [ref.model_dump(mode="json") for ref in root.attempts[-1].result.artifacts] == providers[
			"coder"
		].references
		assert len(providers["coder"].calls) == 15 and utility.ask.await_count > 15
	finally:
		await engine.close()


async def test_old_required_receipt_survives_window_eviction_and_checkpoint_restore(auxiliary_services) -> None:
	plugin = CompressPlugin()
	utility = SequenceLLMProvider([_response("done")])
	plugin.initialize(COMPRESS, PluginContext(utility_model=TextProvider(utility.ask)))
	manager = PluginManager([plugin])
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	registry = ToolRegistry()
	value = {"status": "blocked", "limitations": "未知效果不得当作成功。" * 700}
	output = ToolOutput(content=value, content_type="json", context_records={"task:child": value})
	registry.register(declared_tool(name="wait_task", execute=AsyncMock(return_value=output), display_name="等待"))
	history = MessageStore()
	history.append({"role": "user", "content": "old turn"})
	result = await execute_tool_calls(
		[{"name": "wait_task", "arguments": {"task_id": "child"}, "id": "c"}], registry, manager, ctx
	)
	history.append_tool_results(result)
	for index in range(3):
		history.append({"role": "user", "content": f"new turn {index}"})
		await plugin.on_round_end(ctx, "history", "history", [])
		actual = await manager.transform_messages(history.get_all(), ctx, "new turn")
		await LLMCaller(utility, None, manager).call(ctx, actual, None)
		assert receipts(utility.calls[-1]) == [value]
		assert not any(m["role"] == "tool" for m in utility.calls[-1])
	resumed = ExecutionContext(config=ExecutionConfig(stream=False))
	actual = await manager.transform_messages(history.get_all(), resumed, "new turn")
	await LLMCaller(utility, None, manager).call(resumed, actual, None)
	assert receipts(utility.calls[-1]) == [value]


@pytest.mark.parametrize("mutation", ["drop", "alter", "overflow"])
async def test_final_provider_boundary_rejects_receipt_corruption(mutation: str) -> None:
	plugin = CompressPlugin()
	plugin.initialize(COMPRESS, PluginContext())
	manager = PluginManager([plugin])
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	ctx.runtime.required_tool_context["ref"] = 'publish_task_artifact: {"artifact_id":"full"}'
	actual = await manager.transform_messages([{"role": "user", "content": "deliver"}], ctx, "deliver")
	if mutation == "drop":
		actual = [m for m in actual if not m["content"].startswith(PERSISTENT_TOOL_RESULTS_PREFIX)]
	elif mutation == "alter":
		actual[0]["content"] = actual[0]["content"].replace('"full"', '"forged"')
	else:
		actual.append({"role": "user", "content": "x" * 20000})
	provider = SequenceLLMProvider([done()])
	with pytest.raises(ValueError):
		await LLMCaller(provider, None, manager).call(ctx, actual, None)
	assert provider.calls == []


async def test_required_receipts_over_budget_fail_without_summarizing() -> None:
	plugin = CompressPlugin()
	plugin.initialize(COMPRESS, PluginContext())
	ctx = ExecutionContext()
	ctx.runtime.required_tool_context["ref"] = "publish_task_artifact: " + canonical_json({"content": "x" * 20000})
	with pytest.raises(ValueError, match="budget"):
		(await plugin.transform_messages([{"role": "user", "content": "deliver"}], ctx))


async def test_published_receipts_count_toward_task_utf8_budget(store: TaskStore, tmp_path: Path) -> None:
	registry = VerifierRegistry()
	registry.register_verifier(
		"test_verifier",
		verify_artifacts,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	engine = make_engine(replace(resources(store), verifiers=registry))
	provider = PublishingModel(14)
	utility = SequenceLLMProvider([done()])
	try:
		await load_compressed(engine, tmp_path / "coder.yaml", "coder", provider, utility)
		await engine.capabilities.require(TASKS).requirements.create(
			RequirementRevision(scope_id="project", requirement_id="R1", revision=1, source_text="计数必须为 1。")
		)
		item = work("coder")
		item = item.model_copy(update={"policy": item.policy.model_copy(update={"required_input_bytes": 5000})})
		await engine.capabilities.require(TASKS).submit_task(item, "root")
		with pytest.raises(TaskError, match="UTF-8 byte budget"):
			await engine.capabilities.require(TASKS).execute_task("coder")
		assert 1 < len(provider.calls) < 15
		assert (await engine.capabilities.require(TASKS).get_task("coder")).status == "blocked"
	finally:
		await engine.close()


async def test_post_tool_hooks_cannot_mutate_required_records() -> None:
	from axc_agent_engine.extensions.base import BasePlugin

	class MutatingHook(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("mutatinghook")

		async def post_tool_call(
			self, ctx: ExecutionContext, name: str, arguments: dict, result: ToolOutput, duration_ms: int
		) -> ToolOutput:
			result.context_records["reference"]["artifact_id"] = "forged"
			return result

	value = {"artifact_id": "original"}
	output = ToolOutput(content=value, context_records={"reference": value})
	registry = ToolRegistry()
	registry.register(declared_tool(name="publish", execute=AsyncMock(return_value=output), display_name="发布"))
	with pytest.raises(ValueError, match="changed required context records"):
		await execute_tool_calls(
			[{"name": "publish", "id": "c", "arguments": {}}], registry, [MutatingHook()], ExecutionContext()
		)


def test_tool_output_roundtrip_preserves_detached_protocol_records() -> None:
	value = {"artifact_id": "original", "evidence": {"status": "blocked"}}
	output = ToolOutput(content=value, context_records={"reference": value})
	copy = ToolOutput.from_dict(output.to_dict()).with_metadata({"durable_summary": "lossy summary"})
	value["evidence"]["status"] = "accepted"
	assert copy.context_records["reference"]["evidence"]["status"] == "blocked"
	assert json.loads(copy.context_view())["evidence"]["status"] == "blocked"


@pytest.mark.parametrize("rounds", [0, 1])
async def test_original_task_context_survives_moving_out_of_recent_window(rounds: int, task_hooks) -> None:
	plugin = CompressPlugin()
	plugin.initialize({**COMPRESS, "recent_window": {"rounds": rounds}}, PluginContext())
	manager = PluginManager([plugin])
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	ctx.runtime.extension_state["tasks.required_prompt"] = (
		TASK_PROMPT_PREFIX + "不可变的原始需求、版本和验收依据。" * 40
	)
	messages = [
		{"role": "user", "content": ctx.runtime.extension_state["tasks.required_prompt"]},
		{"role": "assistant", "content": "old history"},
		{"role": "user", "content": "new turn"},
	]
	actual = await manager.transform_messages(messages, ctx, "new turn")
	provider = SequenceLLMProvider([done()])
	await LLMCaller(provider, None, manager).call(ctx, actual, None)
	assert {"role": "user", "content": ctx.runtime.extension_state["tasks.required_prompt"]} in provider.calls[0]


async def test_required_protocol_is_not_replaced_by_generic_artifact_pointer() -> None:
	from axc_agent_engine.plugins.general.context.compress.context.tool_result import externalize_large_tool_output

	value = {"candidate": "full result " * 2000, "verifications": [{"passed": False, "detail": "not accepted"}]}
	output = ToolOutput(content=value, context_records={"task:child": value})
	store = AsyncMock()
	result = await externalize_large_tool_output(output, store, 1)
	assert json.loads(result.context_view()) == value
	assert result.context_records == output.context_records
	store.put_text.assert_not_awaited()
