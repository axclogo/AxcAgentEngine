"""Mandatory inputs survive delegation and plugin transforms. 必需输入在委派和插件变换后仍须完整。"""

import pytest

from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import (
	TASK_PROMPT_PREFIX,
	ContextBuilder,
	assert_required_context,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import Constraint, ExecutionPolicy, RequirementRevision
from tests.task_fixtures import contract
from tests.tasks.test_runtime import resources


async def test_missing_inherited_constraint_cannot_be_submitted(service):
	requirements = RequirementService(service.store, "project")
	await requirements.create(
		RequirementRevision(
			scope_id="project",
			requirement_id="guard",
			revision=1,
			source_text="必须保留数据库记录",
			constraints=(Constraint(constraint_id="C1", text="禁止物理删除"),),
		)
	)
	from axc_agent_engine.plugins.runtime.task_runtime.models import AcceptanceCheck, RequirementRef

	data = contract().model_copy(
		update={
			"requirements": (RequirementRef(requirement_id="guard", revision=1),),
			"checks": (AcceptanceCheck(check_id="check", verifier_id="v", requirement_ids=("guard",)),),
		}
	)
	with pytest.raises(TaskError, match="omitted"):
		await service.submit(data, "key")
	data = data.model_copy(update={"constraints": (Constraint(constraint_id="C1", text="禁止物理删除"),)})
	await service.submit(data, "key")


async def test_required_context_budget_overflow_is_explicit(service):
	await service.submit(contract(policy=ExecutionPolicy(required_input_bytes=1)), "key")
	lease = await service.claim("task", "worker", 1)
	builder = ContextBuilder(service.store, resources(service.store).artifacts)
	with pytest.raises(TaskError, match="budget"):
		await builder.build(await service.get("task"), lease)


def test_changing_role_or_text_invalidates_required_context():
	assert_required_context(
		[{"role": "user", "content": TASK_PROMPT_PREFIX + "原始契约"}], TASK_PROMPT_PREFIX + "原始契约"
	)
	for messages in [
		[],
		[{"role": "assistant", "content": TASK_PROMPT_PREFIX + "原始契约"}],
		[{"role": "user", "content": "摘要"}],
	]:
		with pytest.raises(TaskError):
			assert_required_context(messages, TASK_PROMPT_PREFIX + "原始契约")


async def test_pre_llm_hook_cannot_remove_requirement_before_provider_call(task_hooks):
	class Manager:
		def apply_pre_llm_call(self, ctx, messages, tools):
			return [{"role": "user", "content": "被插件改写的任务"}], tools

	ctx = ExecutionContext()
	ctx.runtime.extension_state["tasks.required_prompt"] = TASK_PROMPT_PREFIX + "原始契约"
	caller = LLMCaller(primary=None, fallback=None, plugin_manager=Manager())
	with pytest.raises(TaskError, match="removed or changed"):
		await caller.call(ctx, [{"role": "user", "content": TASK_PROMPT_PREFIX + "原始契约"}], None)


async def test_model_protocol_is_english_and_original_chinese_is_verbatim(service, task_hooks):
	import json
	import re

	from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
	from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider
	from tests.tasks.test_information_flow import done

	constraint = Constraint(constraint_id="C1", text="仅使用整数分，禁止浮点数。")
	await service.submit(contract(constraints=(constraint,)), "key")
	lease = await service.claim("task", "worker", 1)
	prepared = await ContextBuilder(service.store, resources(service.store).artifacts).build(
		await service.get("task"), lease
	)
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	ctx.runtime.extension_state["tasks.required_prompt"] = prepared.prompt
	provider = SequenceLLMProvider([done()])
	await LLMCaller(provider, None, PluginManager([])).call(ctx, [{"role": "user", "content": prepared.prompt}], None)
	prompt = provider.calls[0][0]["content"]
	assert prompt.startswith(TASK_PROMPT_PREFIX)
	payload = decode_context(json.loads(prompt[len(TASK_PROMPT_PREFIX) :]))
	assert payload["requirements"][0]["source_text"] == "计数必须为正整数。"
	assert payload["contract"]["objective"] == contract().objective
	assert payload["contract"]["constraints"] == [constraint.model_dump(mode="json")]
	del payload["requirements"], payload["contract"]["objective"], payload["contract"]["constraints"]
	assert not re.search(r"[\u3400-\u9fff]", TASK_PROMPT_PREFIX + json.dumps(payload, ensure_ascii=False))


async def test_prompt_hash_changes_without_changing_contract_digest(service, monkeypatch):
	import hashlib

	from axc_agent_engine.plugins.runtime.task_runtime.domain import context, tool_context

	assert tool_context.TASK_PROMPT_PREFIX is context.TASK_PROMPT_PREFIX
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	record = await service.get("task")
	builder = ContextBuilder(service.store, resources(service.store).artifacts)
	before = await builder.build(record, lease)
	monkeypatch.setattr(context, "TASK_PROMPT_PREFIX", TASK_PROMPT_PREFIX + "Protocol audit test.\n")
	after = await builder.build(record, lease)
	assert before.manifest.prompt_hash != after.manifest.prompt_hash
	assert after.manifest.prompt_hash == hashlib.sha256(after.prompt.encode("utf-8")).hexdigest()
	assert before.manifest.contract_hash == after.manifest.contract_hash == record.contract.digest
	with pytest.raises(TaskError, match="removed or changed"):
		context.assert_required_context([{"role": "user", "content": before.prompt}], before.prompt)
	context.assert_required_context([{"role": "user", "content": after.prompt}], after.prompt)
