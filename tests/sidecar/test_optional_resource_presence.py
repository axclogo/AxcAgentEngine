"""Empty host adapters remain selected through public sidecar flows. 空宿主适配器仍通过公开旁路流程调用。"""

from pathlib import Path

import pytest

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, TaskSubmission, create_host
from axc_agent_engine.sidecar.eval import (
	AnnotationMatch,
	AnnotationMatcher,
	AnnotationReply,
	AnnotationStore,
	CaseOptionsFactory,
	EvalCase,
	EvalReport,
	EvalRunContext,
	EvalRunner,
	EvalStore,
	InMemoryAnnotationStore,
	InMemoryEvalStore,
	generate_report,
)
from axc_agent_engine.sidecar.multi_agent import MultiAgentSession, SessionConfig
from axc_agent_engine.sidecar.simulation import (
	ActionType,
	AgentAction,
	AgentProfile,
	GeneratedSimulationReport,
	LLMSimulationReportGenerator,
	Scenario,
	ScriptedPolicy,
	SimulationReportGenerator,
	SimulationRunner,
)
from tests.acceptance.test_task_delivery import (
	DeliveryModel,
	candidate,
	compose,
	contract,
	load_agent,
	repository_at,
	requirement,
	tool,
)
from tests.docs.models import ScriptedModel


class EmptyEmbeddings(dict):
	async def embed(self, texts):
		self["texts"] = list(texts)
		return [[1.0, 0.0], [1.0, 0.0]]

	async def close(self):
		raise AssertionError("Host owns this provider")


async def test_matcher_uses_an_initially_empty_embedding_provider():
	store: AnnotationStore = InMemoryAnnotationStore()
	await store.save_reply(AnnotationReply("invoice", answer="paid", metadata={"input": "invoice payment"}))
	provider = EmptyEmbeddings()
	result: AnnotationMatch | None = await AnnotationMatcher(store, embedding_provider=provider).match(
		"billing question"
	)
	assert result is not None and result.method == "vector" and result.reply.answer == "paid"
	assert provider["texts"] == ["billing question", "invoice payment"]


class EmptyJudge(dict):
	async def ask(self, prompt):
		self["prompt"] = prompt
		return "0.37|Host judge inspected the result"

	def __call__(self, case, result):
		self["output"] = result.actual_output
		return 0.37


@pytest.mark.parametrize("kind", ["model", "custom"])
async def test_eval_uses_empty_host_judges_and_persists_their_actual_score(tmp_path, kind):
	path = tmp_path / "agent.yaml"
	path.write_text("name: evaluated\nplugins:\n  react: {enabled: true}\n")
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	store: EvalStore = InMemoryEvalStore()
	judge = EmptyJudge()
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=ScriptedModel(["actual"])))
		runner = EvalRunner(host, agent.name, store=store)
		factory: CaseOptionsFactory = lambda case, index: {"case_index": index}
		results = await runner.run_cases(
			[EvalCase("question", expected_output="different")],
			judge_llm=judge if kind == "model" else None,
			custom_judge=judge if kind == "custom" else None,
			run_id="judged",
			context=EvalRunContext(case_metadata=factory),
		)
		assert results[0].score == 0.37 and results[0].actual_output == "actual"
		assert await store.list_results("judged") == results
		report: EvalReport = generate_report(results)
		assert report.total_cases == 1 and report.avg_score == 0.37 and report.summary()
		if kind == "model":
			assert "actual" in judge["prompt"] and results[0].judge_reason == "Host judge inspected the result"
		else:
			assert judge["output"] == "actual"
	finally:
		await host.close()


class EmptyReportGenerator(dict):
	async def generate(self, report):
		self["report"] = report
		return GeneratedSimulationReport(summary="Host report", key_findings=["Actual state changed"])


class EmptyReportModel(dict):
	async def ask(self, prompt):
		self["prompt"] = prompt
		return '{"summary":"Host report","key_findings":["Actual state changed"],"risks":[],"recommendations":[]}'


@pytest.mark.parametrize("kind", ["generator", "model"])
async def test_simulation_calls_empty_report_resources_after_real_state_transition(kind):
	scenario = Scenario(id="report", title="Resource report", agents=[AgentProfile(name="worker")], max_steps=1)
	action = AgentAction(
		actor="worker", type=ActionType.INVESTIGATE, intent="inspect", parameters={"facts_added": ["observed"]}
	)
	resource = EmptyReportGenerator() if kind == "generator" else EmptyReportModel()
	generator: SimulationReportGenerator = resource if kind == "generator" else LLMSimulationReportGenerator(resource)
	report = await SimulationRunner(
		policies={"worker": ScriptedPolicy("worker", [action])}, report_generator=generator
	).run(scenario)
	assert report.summary == "Host report" and report.metrics["key_findings"] == ["Actual state changed"]
	assert report.final_state.facts == ["worker performed investigate: inspect", "observed"]
	assert len(report.timeline) == 1
	if kind == "generator":
		assert resource["report"] is report
	else:
		assert '"steps": 1' in resource["prompt"]


class EmptyScheduler(dict):
	def steps_per_round(self, agents):
		return 1

	def select_speakers(self, shared, agents, step):
		self["step"] = step
		return [next(agent for agent in agents if agent.name == "correction")]


class EmptyStopCondition(dict):
	async def should_stop(self, shared, round_num):
		self["round"] = round_num
		return True, "Host stopped before dispatch"


async def session_host(root):
	workspace = repository_at(root)
	host, _ = await compose(root)
	await load_agent(host, root, "a", DeliveryModel([]))
	await load_agent(
		host,
		root,
		"correction",
		DeliveryModel([tool("file_write", {"path": "src/correction.txt", "content": "7\n"}), candidate(7)]),
	)
	await requirement(host.tasks)

	def factory(turn):
		return TaskSubmission(contract=contract(turn.agent_name, workspace), idempotency_key=turn.agent_name)

	return host, factory


async def test_empty_scheduler_controls_which_real_task_is_delivered_and_verified(tmp_path):
	host, factory = await session_host(tmp_path)
	scheduler = EmptyScheduler()
	try:
		session = MultiAgentSession(
			[host.get_agent("a"), host.get_agent("correction")],
			host.tasks,
			factory,
			SessionConfig(max_rounds=1, scheduler=scheduler),
		)
		assert await session.run() == '[correction] {"value":7}'
		assert scheduler["step"] == 0 and await host.tasks.find_task("a") is None
		record = await host.tasks.get_task("correction")
		assert record.status == "accepted" and record.attempts[-1].verifications[0].passed
		assert Path(record.attempts[-1].workspace.root, "src/correction.txt").read_text() == "7\n"
	finally:
		await host.close()


async def test_empty_stop_condition_prevents_real_task_dispatch(tmp_path):
	host, factory = await session_host(tmp_path)
	stop = EmptyStopCondition()
	try:
		session = MultiAgentSession(
			[host.get_agent("a")], host.tasks, factory, SessionConfig(max_rounds=1, stop_condition=stop)
		)
		events = [event async for event in session.stream()]
		assert events[-1].content == "Host stopped before dispatch" and stop["round"] == 0
		assert await host.tasks.find_task("a") is None
		assert not list((tmp_path / "worktrees").iterdir())
	finally:
		await host.close()
