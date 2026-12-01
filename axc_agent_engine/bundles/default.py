"""Explicit official Agent composition, separate from the kernel. 独立于内核的官方 Agent 显式组合。"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from sys import exception

from axc_agent_engine.bundles.errors import RuntimeInitializationError
from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources
from axc_agent_engine.extensions.agent_ports import AgentHostPort, AgentPort
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.host import ConcurrencyConfig, HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.registry import PluginRegistryPort
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.runtime_services import AGENT_FACTORY, AGENT_HOST_FACTORY
from axc_agent_engine.kernel import Kernel, Plugin


def runtime_plugins() -> tuple[Plugin, ...]:
	from axc_agent_engine.plugins.agent_runtime.plugin import plugin as agent
	from axc_agent_engine.plugins.model_runtime.plugin import plugin as model
	from axc_agent_engine.plugins.react.service import plugin as react
	from axc_agent_engine.plugins.risk_guard.service import plugin as risk
	from axc_agent_engine.plugins.session_runtime.plugin import plugin as session
	from axc_agent_engine.plugins.tool_runtime.plugin import plugin as tools
	from axc_agent_engine.plugins.workflow_runtime.plugin import plugin as workflow

	return session, tools, model, workflow, react, risk, agent


@contextmanager
def _runtime_scope(parent: Kernel | None) -> Iterator[Kernel]:
	"""Keep failed synchronous composition reclaimable. 保留同步组合失败后的可回收资源归属。"""
	kernel = Kernel() if parent is None else parent.child()
	complete = False
	try:
		if parent is None:
			kernel.mount_sync(runtime_plugins())
		yield kernel
		complete = True
	finally:
		if not complete:
			original = exception()
			assert original is not None
			failure = RuntimeInitializationError(original, kernel)
			if isinstance(original, Exception):
				raise failure from original
			original.__dict__["runtime_initialization"] = failure
			original.add_note("Cleanup remains owned: await error.runtime_initialization.close()")


def create_runtime_kernel() -> Kernel:
	with _runtime_scope(None) as kernel:
		return kernel


def create_agent_host(
	*,
	resources: dict[str, object] | ResourceRegistry | None = None,
	concurrency: ConcurrencyConfig | None = None,
	plugin_registry: PluginRegistryPort | None = None,
	runtime_plugins: Sequence[Plugin] = (),
	services: HostServices | None = None,
) -> AgentHostPort:
	"""Compose a host with owned defaults or an isolated child of the supplied kernel. 装配默认宿主或注入内核的隔离子宿主。"""
	services = HostServices() if services is None else services
	with _runtime_scope(services.kernel) as kernel:
		host = kernel.require(AGENT_HOST_FACTORY)(
			kernel=kernel,
			resources=resources,
			concurrency=concurrency,
			plugin_registry=plugin_registry,
			services=replace(services, kernel=None),
		)
		kernel.mount_sync(runtime_plugins)
		return host


def create_agent(
	plugins: list[BasePlugin],
	*,
	definition: AgentDefinition,
	models: AgentModels,
	resources: AgentResources | None = None,
	kernel: Kernel | None = None,
) -> AgentPort:
	"""Compose one Agent and transfer its dedicated runtime lifetime. 装配单个 Agent 并移交专属运行时生命周期。"""
	resources = AgentResources() if resources is None else resources
	if resources.scope is not None or resources.release is not None:
		raise ValueError("create_agent owns its scope; inject a parent with kernel or construct Agent explicitly")
	with _runtime_scope(kernel) as runtime:
		bound = replace(resources, scope=runtime.scope.child(), release=runtime.close)
		return runtime.require(AGENT_FACTORY)(plugins, definition=definition, models=models, resources=bound)
