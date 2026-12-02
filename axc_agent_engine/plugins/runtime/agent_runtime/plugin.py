"""Agent and request driver provider. Agent 与请求驱动提供者。"""

from pathlib import Path

from axc_agent_engine.extensions.runtime_services import (
	AGENT_FACTORY,
	AGENT_HOST_FACTORY,
	EXECUTOR_FACTORY,
	MESSAGE_STORE_FACTORY,
	MODEL_CALLER_FACTORY,
	MODEL_RUN,
	SESSION_FACTORY,
	TOOL_EXECUTOR,
	TOOL_POLICY_FACTORY,
	TOOL_REGISTRY_FACTORY,
	WORKFLOW_FACTORY,
)
from axc_agent_engine.kernel import Plugin, Scope, load_manifest


def setup(scope: Scope) -> None:
	from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
	from axc_agent_engine.plugins.runtime.agent_runtime.executor import Executor
	from axc_agent_engine.plugins.runtime.agent_runtime.host import Host

	scope.provide(AGENT_FACTORY, Agent)
	scope.provide(AGENT_HOST_FACTORY, Host)
	scope.provide(EXECUTOR_FACTORY, Executor)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(
		AGENT_FACTORY,
		AGENT_HOST_FACTORY,
		EXECUTOR_FACTORY,
		MODEL_CALLER_FACTORY,
		SESSION_FACTORY,
		TOOL_REGISTRY_FACTORY,
		TOOL_EXECUTOR,
		WORKFLOW_FACTORY,
		TOOL_POLICY_FACTORY,
		MESSAGE_STORE_FACTORY,
		MODEL_RUN,
	),
)
