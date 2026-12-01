"""A host-defined single model turn. 宿主实现的单轮回答策略。"""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path

from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin, StrategyRuntime
from axc_agent_engine.kernel import load_manifest


class SingleReplyLoop:
	def __init__(self, runtime: StrategyRuntime) -> None:
		self.runtime = runtime

	async def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]:
		runtime = self.runtime
		runtime.begin_round()
		async with aclosing(runtime.call_model(message)) as response:
			async for item in response:
				if isinstance(item, Event):
					yield item
				else:
					runtime.append_message(item.message)
					content = item.message["content"]
					await runtime.end_round(message, content, [])
					yield Event.done(content)


class SingleReplyPlugin(ExecutionStrategyPlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	config_schema = config_schema(manifest.id, manifest.name, "单次调用模型并返回回复。", [])

	def create_loop(self, runtime: StrategyRuntime) -> SingleReplyLoop:
		return SingleReplyLoop(runtime)
