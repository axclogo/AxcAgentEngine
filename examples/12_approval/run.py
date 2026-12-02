"""Reply to approval and question requests while a run waits. 在运行等待时回复审批与提问。"""

import asyncio
from pathlib import Path

from axc_agent_engine.host import (
	AgentModels,
	ApprovalReply,
	BuiltinToolsPlugin,
	HumanInTheLoopPlugin,
	InteractionChannel,
	PluginRegistry,
	QuestionReply,
	ReActPlugin,
	RunOptions,
	create_host,
)
from examples.model_host import model_from_environment


async def answer_requests(channel: InteractionChannel) -> None:
	async for request in channel:
		if request["type"] == "approval_request":
			print("审批：", request["tool_name"], request["arguments"])
			channel.reply_to_request(request["request_id"], reply=ApprovalReply(approved=True, reason="Demo approved"))
		elif request["type"] == "question":
			print("问题：", request["question"])
			channel.reply_to_request(request["request_id"], reply=QuestionReply(answer="中文"))


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin, HumanInTheLoopPlugin])
	host = create_host(plugin_registry=registry)
	channel = InteractionChannel()
	try:
		agent = await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(models=models)
		async with asyncio.TaskGroup() as group:
			group.create_task(answer_requests(channel))
			run = group.create_task(
				agent.run("先询问回复语言，再查询当前时间。", options=RunOptions(interaction_channel=channel))
			)
		print(run.result())
		return run.result()
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())
