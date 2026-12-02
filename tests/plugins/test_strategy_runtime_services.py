"""Strategy operations resolve declared model-turn services. 策略操作解析明确注入的模型轮次服务。"""

from unittest.mock import AsyncMock, Mock

from axc_agent_engine.extensions.agent_ports import HookManagerPort, ModelStreamPort
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ModelCallerPort, ToolRegistryPort
from axc_agent_engine.extensions.runtime_services import MODEL_TURN
from axc_agent_engine.extensions.strategy import ReActTurnResult
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.agent_runtime.strategy_runtime import BoundStrategyRuntime
from tests.kernel.helpers import make_plugin


async def test_strategy_runtime_model_turn_calls_injected_service():
	kernel = Kernel()
	seen = []
	result = ReActTurnResult(message={"role": "assistant"}, content="custom")

	async def model_turn(runtime, message):
		seen.append((runtime, message))
		yield Event.done("custom")
		yield result

	kernel.mount_sync(
		[make_plugin("custom_turn", lambda scope: scope.provide(MODEL_TURN, model_turn), provides=(MODEL_TURN,))]
	)
	runtime = BoundStrategyRuntime(
		Mock(spec=ModelCallerPort),
		Mock(spec=ToolRegistryPort),
		Mock(spec=HookManagerPort),
		ExecutionContext(services=ExecutionServices(capabilities=kernel.scope)),
		Mock(spec=MessageStorePort),
		Mock(spec=ModelStreamPort),
		AsyncMock(),
	)
	events = [event async for event in runtime.model_turn("question")]
	assert events[-1] is result
	assert seen == [(runtime, "question")]
	await kernel.close()
