"""Public evaluations never fabricate provider success. 公开评测不伪造供应方成功。"""

import pytest

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.sidecar.eval import (
	AnnotationMatcher,
	AnnotationReply,
	EmbeddingProvider,
	EvalCase,
	EvalRunner,
	InMemoryAnnotationStore,
	InMemoryEvalStore,
)
from axc_agent_engine.sidecar.simulation import (
	ActionType,
	AgentAction,
	AgentProfile,
	LLMSimulationReportGenerator,
	Scenario,
	ScriptedPolicy,
	SimulationEventType,
	SimulationRunner,
)
from tests.docs.models import ScriptedModel


class FailingJudge:
	def __init__(self, error):
		self.error = error
		self.prompts = []

	async def ask(self, prompt):
		self.prompts.append(prompt)
		raise self.error


@pytest.mark.parametrize("invalid", [False, True])
async def test_public_evaluation_does_not_persist_fabricated_score(tmp_path, invalid):
	path = tmp_path / "agent.yaml"
	path.write_text("name: evaluated\nplugins:\n  react: {enabled: true}\n")
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	store = InMemoryEvalStore()
	error = RuntimeError("judge unavailable")
	judge = ScriptedModel(["not a score"]) if invalid else FailingJudge(error)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=ScriptedModel(["actual"])))
		runner = EvalRunner(host, agent.name, store=store)
		with pytest.raises(ValueError if invalid else RuntimeError) as raised:
			await runner.run_cases([EvalCase("question", expected_output="answer")], judge_llm=judge, run_id="failed")
		assert await store.list_results("failed") == []
		if not invalid:
			assert raised.value is error and "actual" in judge.prompts[0]
	finally:
		await host.close()


async def test_embedding_failure_does_not_return_lexical_match():
	store = InMemoryAnnotationStore()
	await store.save_reply(AnnotationReply("a", answer="paid", metadata={"input": "invoice payment status"}))
	error = ConnectionError("vector service unavailable")

	class Embeddings:
		async def embed(self, texts):
			assert texts == ["invoice payment", "invoice payment status"]
			raise error

		async def close(self):
			raise AssertionError("Host owns the provider")

	provider: EmbeddingProvider = Embeddings()
	assert await AnnotationMatcher(store, threshold=0.5).match("invoice payment") is not None
	with pytest.raises(ConnectionError) as raised:
		await AnnotationMatcher(store, embedding_provider=provider, threshold=0.5).match("invoice payment")
	assert raised.value is error
	assert (await store.get_reply("a")).answer == "paid"


async def test_report_provider_failure_keeps_actual_step_but_emits_no_done():
	error = RuntimeError("report provider down")
	judge = FailingJudge(error)
	runner = SimulationRunner(
		policies={
			"worker": ScriptedPolicy(
				"worker", [AgentAction(actor="worker", type=ActionType.INVESTIGATE, intent="check")]
			)
		},
		report_generator=LLMSimulationReportGenerator(judge),
	)
	scenario = Scenario(id="s", title="Report", agents=[AgentProfile(name="worker")], max_steps=1)
	events = []
	with pytest.raises(RuntimeError) as raised:
		async for event in runner.stream(scenario):
			events.append(event)
	assert raised.value is error
	assert any(event.type == SimulationEventType.STEP_COMPLETED for event in events)
	assert not any(event.type == SimulationEventType.DONE for event in events)
	assert '"steps": 1' in judge.prompts[0]
