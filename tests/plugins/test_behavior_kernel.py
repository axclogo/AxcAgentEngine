"""Behavior plugins share kernel lifecycle ownership. 行为插件共用基座生命周期所有权。"""

import ast
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

import axc_agent_engine
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.kernel import Kernel, ServiceKey, parse_manifest
from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins, initialized_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.kernel.helpers import make_plugin

VALUE = ServiceKey[int]("test.value", int)


def behavior(name, log, *, dependencies=(), required=(), fail=False):
	class Behavior(BasePlugin):
		category = "capability"

		def initialize(self, config, plugin_ctx):
			super().initialize(config, plugin_ctx)
			log.append(f"start:{self.name}")
			if fail:
				raise ValueError("failed initialize")

		async def close(self):
			log.append(f"close:{self.name}")

	Behavior.manifest = parse_manifest(
		{
			"schema_version": 1,
			"id": "behavior_fixture",
			"name": "行为生命周期夹具",
			"name_en": "Behavior lifecycle fixture",
			"description": "用于回归测试的声明行为依赖和内核回滚。",
			"description_en": "Exercises declared behavior dependencies and kernel-owned rollback in regression tests.",
			"version": "1.0.0",
			"entrypoints": {
				"behavior": {
					"id": name,
					"dependencies": list(dependencies),
					"provides": [],
					"requires": [key.name for key in required],
				}
			},
		},
		"behavior",
	)
	Behavior.services = tuple(required)
	Behavior.config_schema = config_schema([])
	return Behavior


async def test_behavior_scopes_are_distinct_and_pin_declared_runtime_services():
	log = []
	parent = Kernel()
	parent.mount_sync([make_plugin("value", lambda scope: scope.provide(VALUE, 3), provides=(VALUE,))])
	registry = PluginRegistry()
	registry.register_plugins(
		[behavior("first", log, required=(VALUE,)), behavior("second", log, dependencies=("first",))]
	)
	ctx = PluginContext(capabilities=parent.scope)
	with initialized_plugins({"second": {"enabled": True}, "first": {"enabled": True}}, ctx, registry, set()) as active:
		assert active[0]._plugin_ctx.capabilities is not active[1]._plugin_ctx.capabilities
		assert active[0]._plugin_ctx.capabilities.require(VALUE) == 3
		with pytest.raises(ValueError, match="Undeclared"):
			active[1]._plugin_ctx.capabilities.require(VALUE)
		with pytest.raises(ValueError, match="dependants"):
			await parent.unmount("value")
	await active.close()
	assert active == []
	assert log == ["start:first", "start:second", "close:second", "close:first"]
	await parent.unmount("value")
	await parent.close()


async def test_behavior_initialization_failure_retains_kernel_rollback_owner():
	log = []
	registry = PluginRegistry()
	registry.register_plugins([behavior("first", log), behavior("second", log, dependencies=("first",), fail=True)])
	parent = Kernel()
	pending = set()
	with (
		pytest.raises(PluginInitError, match="initialization failed"),
		initialized_plugins(
			{"first": {"enabled": True}, "second": {"enabled": True}},
			PluginContext(capabilities=parent.scope),
			registry,
			pending,
		),
	):
		pytest.fail("invalid activation entered the body")
	await asyncio.gather(*(cleanup.finish() for cleanup in pending))
	assert log == ["start:first", "start:second", "close:second", "close:first"]
	assert parent.scope._children == []
	await parent.close()


async def test_adopted_instances_are_not_reinitialized_and_failed_cleanup_retries():
	log = []
	parent = Kernel()
	first = behavior("first", log)()
	second = behavior("second", log, dependencies=("first",))()
	attempts = []

	async def close():
		attempts.append(1)
		if len(attempts) == 1:
			raise OSError("busy")

	second.close = close
	active = adopt_plugins([second, first], parent.scope)
	assert adopt_plugins(active, parent.scope) is active
	assert log == []
	with pytest.raises(ExceptionGroup):
		await active.close()
	assert first in active and second in active
	await active.close()
	assert log == ["close:first"]
	assert len(attempts) == 2
	assert active == []
	await parent.close()


def test_public_strategy_and_runtime_contracts_do_not_import_implementations():
	paths = ["agent_ports", "runtime_services", "registry", "strategy"]
	for name in paths:
		tree = ast.parse((Path(axc_agent_engine.__file__).resolve().parent / "extensions" / f"{name}.py").read_text())
		assert all(
			not (node.module or "").startswith("axc_agent_engine.plugins")
			for node in ast.walk(tree)
			if isinstance(node, ast.ImportFrom)
		)
	result = subprocess.run(
		[
			sys.executable,
			"-c",
			"import sys; import axc_agent_engine.extensions.runtime_services; assert not any(n.startswith('axc_agent_engine.plugins.') for n in sys.modules)",
		],
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode == 0, result.stderr


async def test_bound_behavior_collection_rejects_hot_mutation():
	parent = Kernel()
	plugin = behavior("fixed", [])()
	active = adopt_plugins([plugin], parent.scope)
	for mutate in (lambda: active.clear(), lambda: active.remove(plugin), lambda: active.append(plugin)):
		with pytest.raises(RuntimeError, match="fixed"):
			mutate()
	with pytest.raises(RuntimeError, match="fixed"):
		active[:] = []
	assert active == [plugin]
	await parent.close()
	assert active == []


async def test_failed_behavior_keeps_owned_registry_alive_until_retry():
	parent = Kernel()
	log = []
	plugin = behavior("resource", log)()
	attempts = []

	async def cleanup():
		attempts.append(1)
		assert "registry closed" not in log
		if len(attempts) == 1:
			raise OSError("retry")

	plugin.close = cleanup
	active = adopt_plugins([plugin], parent.scope, lambda: log.append("registry closed"))
	with pytest.raises(ExceptionGroup):
		await active.close()
	assert log == []
	await active.close()
	assert log == ["registry closed"]
	await parent.close()
	assert log == ["registry closed"]


async def test_schema_failure_releases_registry_through_retained_scope():
	parent = Kernel()
	log = []
	pending = set()
	with (
		pytest.raises(NotFoundError, match="not registered"),
		initialized_plugins(
			{"unknown": {"enabled": True}},
			PluginContext(capabilities=parent.scope),
			PluginRegistry(),
			pending,
			lambda: log.append("registry closed"),
		),
	):
		pytest.fail("invalid plugin schema entered the body")
	await asyncio.gather(*(cleanup.finish() for cleanup in pending))
	assert log == ["registry closed"]
	await parent.close()


async def test_cancelled_initializer_keeps_per_plugin_rollback_ownership():
	log = []
	registry = PluginRegistry()
	plugin_type = behavior("cancelled", log)

	def initialize(self, config, ctx):
		raise asyncio.CancelledError("cancel initialization")

	plugin_type.initialize = initialize
	registry.register_plugin(plugin_type)
	parent = Kernel()
	pending = set()
	with (
		pytest.raises(asyncio.CancelledError),
		initialized_plugins(
			{"cancelled": {"enabled": True}}, PluginContext(capabilities=parent.scope), registry, pending
		),
	):
		pytest.fail("cancelled setup entered the body")
	await asyncio.gather(*(cleanup.finish() for cleanup in pending))
	assert log == ["close:cancelled"]
	await parent.close()


from axc_agent_engine.extensions.errors import NotFoundError
