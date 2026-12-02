"""Close real registered plugins and retain failed cleanup ownership. 关闭真实注册插件并保留失败清理的归属。"""

import asyncio

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.host import AgentModels, ExecutionTimeoutError, PluginRegistry, ReActPlugin, create_host
from tests.docs.models import ScriptedModel
from tests.manifests import behavior_manifest


class ClosingPlugin(BasePlugin):
	manifest = behavior_manifest("closing_resource")
	config_schema = config_schema("closing_resource", "Closing", "Owned cleanup acceptance.", [])

	def __init__(self, mode, error):
		super().__init__()
		self.mode, self.error = mode, error
		self.calls = 0
		self.finished = False

	async def close(self):
		self.calls += 1
		if self.calls > 1:
			return
		try:
			if self.mode == "supplier_timeout":
				raise self.error
			try:
				await asyncio.Future()
			except asyncio.CancelledError:
				if self.mode == "late_success":
					return
				raise
		finally:
			self.finished = True
			if self.mode == "cleanup_error":
				raise self.error


def leaves(error):
	if isinstance(error, BaseExceptionGroup):
		return [leaf for child in error.exceptions for leaf in leaves(child)]
	return [error]


@pytest.mark.parametrize("mode", ["supplier_timeout", "cleanup_error", "late_success"])
async def test_public_agent_close_preserves_errors_and_retries_timed_out_plugin(tmp_path, mode):
	original = TimeoutError("supplier close timeout") if mode == "supplier_timeout" else RuntimeError("close cleanup")
	plugin = ClosingPlugin(mode, original)
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	registry.register_factory(plugin.name, lambda: plugin, plugin_cls=ClosingPlugin)
	config = tmp_path / "agent.yaml"
	config.write_text("name: closing\nplugins:\n  react: {enabled: true}\n  closing_resource: {enabled: true}\n")
	host = create_host(plugin_registry=registry)
	try:
		agent = await host.load_agent_template(config).instantiate(models=AgentModels(default=ScriptedModel(["ready"])))
		assert await agent.run("hello") == "ready"
		with pytest.raises(ExceptionGroup) as error:
			await agent.close()
		failures = leaves(error.value)
		assert plugin.finished and plugin.calls == 1
		if mode == "late_success":
			assert any(isinstance(item, ExecutionTimeoutError) for item in failures)
		else:
			assert original in failures
		await agent.close()
		assert plugin.calls == 2
	finally:
		await host.close()
