"""Explicit ReAct execution services. 显式提供 ReAct 执行服务。"""

from collections.abc import AsyncIterator
from pathlib import Path

from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.runtime_services import (
	MODEL_TURN,
	REACT_LOOP_FACTORY,
	REACT_STEP_FACTORY,
	TOOL_EXECUTOR,
)
from axc_agent_engine.extensions.strategy import ReActTurnResult, StrategyRuntime
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.general.reasoning.react.kernel import ReActKernel
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActLoop
from axc_agent_engine.plugins.general.reasoning.react.turn import ReActTurnRunner


def model_turn(runtime: StrategyRuntime, user_message: str) -> AsyncIterator[Event | ReActTurnResult]:
	runner = ReActTurnRunner(runtime.model_caller, runtime.tools, runtime.hooks, runtime.context, runtime.messages)
	return runner.run(user_message, stream_llm_call=runtime.stream.call)


def setup(scope: Scope) -> None:
	scope.provide(MODEL_TURN, model_turn)
	scope.provide(REACT_LOOP_FACTORY, ReActLoop)
	scope.provide(REACT_STEP_FACTORY, ReActKernel)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(MODEL_TURN, REACT_LOOP_FACTORY, REACT_STEP_FACTORY, TOOL_EXECUTOR),
)
