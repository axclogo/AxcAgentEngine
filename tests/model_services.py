"""Explicit auxiliary service bindings for isolated model consumers. 独立模型消费者显式绑定辅助服务。"""

import pytest

from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.extensions.model_calls import bind_model_services


@pytest.fixture
async def auxiliary_services():
	kernel = create_runtime_kernel()
	try:
		with bind_model_services(kernel.scope):
			yield kernel.scope
	finally:
		await kernel.close()
