"""Execute the learning examples through their public host entrypoints. 通过公开宿主入口运行教学示例。"""

from importlib import import_module

import pytest

from axc_agent_engine.host import AgentModels, TaskStatus
from tests.docs.models import ScriptedModel, tool


@pytest.mark.parametrize("folder", ["01_basic_chat", "04_streaming", "05_custom_plugin", "08_custom_loop"])
async def test_conversation_examples(folder):
	model = ScriptedModel(["verified reply"])
	result = await import_module(f"examples.{folder}.run").main(AgentModels(default=model))
	assert result == "verified reply"
	assert not model.replies and not model.closed


async def test_time_tool_example():
	model = ScriptedModel([[tool("get_time", {})], "time returned"])
	assert await import_module("examples.02_tool_agent.run").main(AgentModels(default=model)) == "time returned"
	assert any(message["role"] == "tool" for message in model.requests[-1][0])


async def test_knowledge_example():
	model = ScriptedModel([[tool("knowledge_search", {"query": "引擎"})], "retrieved answer"])
	from axc_agent_engine.plugins.general.context.knowledge.host import (
		ExternalEmbeddingKnowledgeIndex,
		KnowledgeDocument,
	)
	from tests.knowledge import KeywordEmbedding

	index = ExternalEmbeddingKnowledgeIndex(KeywordEmbedding())
	await index.add_documents([KnowledgeDocument("faq", "AxcAgentEngine 支持 OpenAI 兼容模型")])
	assert (
		await import_module("examples.03_rag_agent.run").main(AgentModels(default=model), index=index)
		== "retrieved answer"
	)
	response = next(message["content"] for message in model.requests[-1][0] if message["role"] == "tool")
	assert "[错误]" not in response and "AxcAgentEngine" in response


async def test_task_candidate_is_independently_accepted():
	model = ScriptedModel([[tool("submit_task_result", {"output": 5, "completed_requirements": ["sum"]})]])
	result = await import_module("examples.10_task_runtime.run").main(AgentModels(default=model))
	assert result.status == TaskStatus.ACCEPTED
	assert result.attempts[-1].result.output == 5
	assert all(check.passed for check in result.attempts[-1].verifications)


async def test_approval_and_question_are_answered(capsys):
	model = ScriptedModel(
		[
			[tool("ask_human", {"question": "使用哪种语言？"})],
			[tool("get_time", {}, "clock")],
			"中文时间回复",
		]
	)
	result = await import_module("examples.12_approval.run").main(AgentModels(default=model))
	assert result == "中文时间回复"
	assert "审批：" in capsys.readouterr().out
	assert any("中文" in str(message) for message in model.requests[-1][0] if message["role"] == "tool")


async def test_memory_survives_conversation_reset():
	model = ScriptedModel([[tool("memory_add", {"content": "我喜欢乌龙茶"})], "记住了", "你喜欢乌龙茶"])
	answer, keys = await import_module("examples.13_memory.run").main(AgentModels(default=model))
	assert answer == "你喜欢乌龙茶" and keys
	assert "乌龙茶" in model.requests[-1][0][0]["content"]
	assert not any(message.get("content") == "记住了" for message in model.requests[-1][0])


async def test_compaction_boundary_is_persisted():
	model = ScriptedModel(["已记下", "需要双语", "待办：编写中英文说明文档"])
	state = await import_module("examples.14_compaction.run").main(AgentModels(default=model))
	assert state.summary == "待办：编写中英文说明文档"
	assert state.rounds_covered == state.round_count == 2


@pytest.mark.parametrize("mode", [{}, {"cancel": True}, {"fork": True}])
async def test_live_input_examples_complete(mode, capsys):
	await import_module("examples.09_live_input.run").main(**mode)
	output = capsys.readouterr().out
	assert ("cancelled" if mode.get("cancel") else "done") in output
	if mode.get("fork"):
		assert "已检查英文文档" in output


@pytest.mark.parametrize(
	"module",
	[
		"06_multi_agent.run_group_chat",
		"06_multi_agent.run_supervisor",
		"07_simulation.run_debate",
		"07_simulation.run_redblue",
	],
)
async def test_discussion_examples_execute_task_contracts(module, capsys):
	from tests.docs.models import DiscussionModel

	model = DiscussionModel([])
	await import_module("examples." + module).main(AgentModels(default=model))
	assert model.requests
	output = capsys.readouterr().out
	assert "结束：" in output
	if module.endswith("run_supervisor"):
		assert model.assignments == 2 and "[developer]" in output
	assert not model.closed


async def test_workspace_example_exports_verified_patch():
	model = ScriptedModel(
		[
			[tool("file_write", {"path": "src/result.txt", "content": "verified edit\n"})],
			[tool("submit_task_result", {"output": "edited", "completed_requirements": ["edit"]}, "submit")],
		]
	)
	record, patch = await import_module("examples.15_workspace.run").main(AgentModels(default=model))
	assert record.status == TaskStatus.ACCEPTED and b"+verified edit\n" in patch
	assert record.attempts[-1].verifications[0].passed
