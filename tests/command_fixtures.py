"""Explicit host command resources for integration tests. 集成测试的显式宿主命令资源。"""

import pytest

from axc_agent_engine.adapters.commands.local import LocalSubprocessExecutor
from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices


@pytest.fixture
async def command_context():
	kernel = create_runtime_kernel()
	ctx = ExecutionContext(services=ExecutionServices(capabilities=kernel.scope))

	def configured(context):
		return {"command_executor": LocalSubprocessExecutor(), "exec_ctx": ctx, **context}

	try:
		yield configured
	finally:
		await kernel.close()
