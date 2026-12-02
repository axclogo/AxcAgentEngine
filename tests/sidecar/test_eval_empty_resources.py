"""Persist real evaluations into initially empty stores. 将真实评测写入初始为空的存储。"""

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.sidecar.eval import AnnotationReply, EvalCase, EvalDataset, EvalRunner
from tests.docs.models import ScriptedModel


class SizedEvalStore(dict):
	async def save_case(self, suite_id, case):
		self["case", suite_id, case.case_id] = case

	async def list_cases(self, suite_id):
		return [value for (kind, suite, identifier), value in self.items() if (kind, suite) == ("case", suite_id)]

	async def save_result(self, run_id, result):
		self["result", run_id, result.case_id] = result

	async def list_results(self, run_id):
		return [value for (kind, run, identifier), value in self.items() if (kind, run) == ("result", run_id)]

	async def delete_run(self, run_id):
		for key in list(self):
			if key[:2] == ("result", run_id):
				del self[key]


class SizedAnnotations(dict):
	def __init__(self):
		super().__init__()
		self.lookups = []

	async def save_reply(self, reply):
		self[reply.case_id] = reply

	async def get_reply(self, case_id):
		self.lookups.append(case_id)
		return self.get(case_id)

	async def list_replies(self):
		return list(self.values())


async def test_real_agent_evaluation_uses_empty_stores_and_retains_them(tmp_path):
	config = tmp_path / "eval.yaml"
	config.write_text("name: evaluated\nplugins:\n  react: {enabled: true}\n")
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	store, annotations = SizedEvalStore(), SizedAnnotations()
	model = ScriptedModel(["answer", "corrected"])
	try:
		agent = await host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		runner = EvalRunner(host, agent.name, store=store, annotation_store=annotations)
		assert await runner.run_suite("empty") == []
		results = await runner.run_dataset(EvalDataset("suite", [EvalCase("question", case_id="case")]))
		assert annotations.lookups == ["case"]
		assert await store.list_results("suite") == results
		assert len(await store.list_cases("suite")) == 1
		await annotations.save_reply(AnnotationReply("case", answer="corrected"))
		results = await runner.run_suite("suite", run_id="second")
		assert results[0].score == 1.0
		assert await store.list_results("second") == results
	finally:
		await host.close()
	assert await store.list_results("suite") and await annotations.get_reply("case")
	assert not model.closed
