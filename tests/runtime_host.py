"""Explicit runtime composition for isolated component tests. 独立组件测试显式装配运行时。"""

from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices


def runtime_context(**kwargs):
	services = kwargs.pop("services", None)
	if services is None:
		services = ExecutionServices()
	if services.capabilities is None:
		services.capabilities = create_runtime_kernel().scope
	return ExecutionContext(services=services, **kwargs)
