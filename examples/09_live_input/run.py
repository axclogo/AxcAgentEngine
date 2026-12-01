"""One offline POR run with live progress and a follow-up. 离线演示计划进度与运行中插话。"""

import argparse
import asyncio
import json
from pathlib import Path

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.bundles.builtin import PORPlugin
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.execution import ExecutionServices
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMStreamChunk
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry


class DemoModel:
	model = "offline-demo"
	tool_name_mapping = None

	def __init__(self):
		self.release = asyncio.Event()

	async def chat(self, messages, tools=None, **options):
		prompt = messages[-1]["content"]
		if prompt.startswith("评估以下步骤的执行结果。"):
			done = "剩余步骤数：0" in prompt
			observation = {"step_ok": True, "goal_achieved": done, "action": "done" if done else "continue"}
			return LLMResponse(message=LLMMessage(content=json.dumps(observation)))
		revised = "用户补充：" in prompt
		revised_step = "检查英文文档" if "检查英文" in messages[-1]["content"] else "整理中文文档"
		steps = [revised_step] if revised else ["读取目录", "整理全部文档"]
		plan = {
			"goal": steps[-1],
			"steps": [
				{"step_id": i, "description": text, "depends_on": [i - 1] if i > 1 else []}
				for i, text in enumerate(steps, 1)
			],
		}
		return LLMResponse(message=LLMMessage(content=json.dumps(plan, ensure_ascii=False)))

	async def stream(self, messages, tools=None, **options):
		await self.release.wait()
		text = "已按补充要求整理中文文档" if any("只整理中文" in str(m) for m in messages) else "已读取目录"
		if any("检查英文" in str(m) for m in messages):
			text = "已检查英文文档"
		yield LLMStreamChunk(content_delta=text)

	async def ask(self, prompt, **options):
		response = await self.chat([{"role": "user", "content": prompt}], **options)
		return response.message.content

	async def close(self):
		pass


async def main(cancel=False, fork=False):
	registry = PluginRegistry()
	registry.register(PORPlugin)
	store = InMemoryCheckpointStore()
	engine = create_agent_host(
		plugin_registry=registry, services=HostServices(execution=ExecutionServices(checkpoint_store=store))
	)
	model = DemoModel()
	try:
		agent = engine.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(
			models=AgentModels(default=model)
		)
		terminal = None
		async for event in agent.stream("整理文档", session_id="docs", metadata={"run_id": "demo"}):
			if event.type == EventType.ERROR:
				raise RuntimeError(event.content)
			if event.type in {EventType.DONE, EventType.CANCELLED}:
				terminal = event.type
			if event.type == EventType.STEP_START and not model.release.is_set():
				print(event.type.value, event.content)
				print(await agent.send_message("demo", "剩下的只整理中文", session_id="docs", message_id="only-zh"))
				if cancel:
					engine.cancel_run("demo")
				else:
					model.release.set()
			if event.type == EventType.CANCELLED:
				print(event.type.value, event.metadata.get("unprocessed_message_ids", []))
			if event.type in {EventType.PLAN_CREATED, EventType.DONE}:
				print(event.type.value, event.content, event.metadata.get("processed_message_ids", []))
		if terminal != (EventType.CANCELLED if cancel else EventType.DONE):
			raise RuntimeError("Demo stream ended without its expected terminal event")
		if fork:
			model.release.set()
			await fork_example(agent, store)
	finally:
		await engine.close()


async def fork_example(agent, store):
	cut = next(cp for cp in await store.list("demo") if cp.forkable and cp.state["phase"] == "plan_created")
	child = await agent.fork_run("demo", cut.id)
	print("fork", child.session_id, child.run_id)
	completed = False
	async for event in agent.resume_stream(child.run_id, "改为检查英文文档"):
		if event.type == EventType.ERROR:
			raise RuntimeError(event.content)
		if event.type == EventType.DONE:
			completed = True
			print(event.type.value, event.content)
	if not completed:
		raise RuntimeError("Fork stream ended without DONE")


if __name__ == "__main__":
	parser = argparse.ArgumentParser()
	parser.add_argument("--cancel", action="store_true")
	parser.add_argument("--fork", action="store_true")
	options = parser.parse_args()
	asyncio.run(main(options.cancel, options.fork))
