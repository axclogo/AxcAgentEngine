"""Use an empty host workflow factory through an actual Agent run. 通过真实 Agent 运行使用空宿主工作流工厂。"""

import pytest

from axc_agent_engine.bundles.default import runtime_plugins, runtime_scope
from axc_agent_engine.extensions.runtime_services import AGENT_HOST_FACTORY, WORKFLOW_FACTORY
from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryCheckpointStore,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
)
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.workflow_runtime import workflow_runtime_plugin
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow import MemoryWorkflowRuntime
from tests.docs.models import ScriptedModel


class HostWorkflow(MemoryWorkflowRuntime):
	def __init__(self):
		super().__init__()
		self.resumes = []

	def resume(self, request):
		self.resumes.append(request.run_id)
		return super().resume(request)


class WorkflowFactory:
	def __init__(self, fail_first):
		self.instances = []
		self.failure = OSError("workflow factory unavailable") if fail_first else None

	def __len__(self):
		return len(self.instances)

	def __call__(self):
		if self.failure is not None:
			failure, self.failure = self.failure, None
			raise failure
		runtime = HostWorkflow()
		self.instances.append(runtime)
		return runtime


@pytest.mark.parametrize("fail_first", [False, True])
async def test_workflow_service_uses_empty_factory_and_recovers_initialization_failure(tmp_path, fail_first):
	path = tmp_path / "agent.yaml"
	path.write_text("name: workflow\nplugins:\n  react: {enabled: true}\n")
	factory = WorkflowFactory(fail_first)
	store = InMemoryCheckpointStore()
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	parent = Kernel()
	provider = workflow_runtime_plugin(factory)
	parent.mount_sync([*(item for item in runtime_plugins() if WORKFLOW_FACTORY not in item.provides), provider])
	with runtime_scope(parent) as kernel:
		host = kernel.require(AGENT_HOST_FACTORY)(
			kernel=kernel, plugin_registry=registry, services=HostServices(checkpoint_store=store)
		)
	assert not factory
	try:
		template = host.load_agent_template(path)
		model = ScriptedModel(["done"])
		if fail_first:
			original = factory.failure
			with pytest.raises(OSError) as failure:
				await template.instantiate(models=AgentModels(default=model))
			assert failure.value is original and host.list_agents() == []
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("hello", options=RunOptions(run_id="workflow-run")) == "done"
		assert await agent.resume_run("workflow-run") == "done"
		assert len(factory.instances) == 1 and factory.instances[0].resumes == ["workflow-run"]
		assert len(model.requests) == 1
	finally:
		await host.close()
		assert parent.require(WORKFLOW_FACTORY) is factory
		await parent.close()

	assert (await store.get_latest_checkpoint("workflow-run")).run_id == "workflow-run"
