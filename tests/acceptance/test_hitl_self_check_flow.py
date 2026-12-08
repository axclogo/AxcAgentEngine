"""Offline model acceptance for approval self-check. 离线模型验证审批自检流程。"""

import asyncio
import json
import re

from axc_agent_engine.host import (
	AgentModels,
	BuiltinToolsPlugin,
	CommandResult,
	HostServices,
	HumanInTheLoopPlugin,
	InteractionChannel,
	LLMMessage,
	LLMResponse,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	create_host,
)


class RecordingCommandExecutor:
	def __init__(self):
		self.commands = []

	async def run(self, spec):
		self.commands.append(spec.argv)
		return CommandResult(0, stdout="deployed")


class SelfCheckModel:
	model = "offline-self-check"
	tool_name_mapping = None

	def __init__(self):
		self.calls = 0

	async def chat(self, messages, tools=None, *, context=None, **kwargs):
		self.calls += 1
		if self.calls == 1:
			content = ""
		elif self.calls == 2:
			content = "部署修复版本，因为当前版本无法启动，影响是服务会短暂重启。"
		else:
			return LLMResponse(message=LLMMessage(content="finished"))
		return LLMResponse(
			message=LLMMessage(
				content=content,
				tool_calls=[
					{
						"id": f"shell-{self.calls}",
						"type": "function",
						"function": {"name": "shell", "arguments": '{"command": "deploy"}'},
					}
				],
			)
		)


async def test_approval_self_check_round_trip_through_public_host(tmp_path):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin, HumanInTheLoopPlugin])
	executor = RecordingCommandExecutor()
	host = create_host(plugin_registry=registry, services=HostServices(command_executor=executor))
	path = tmp_path / "self-check.yaml"
	path.write_text(
		"name: self-check\n"
		f"runtime: {{strategy: react, allowed_capabilities: [shell], workspace: {tmp_path}}}\n"
		"plugins:\n"
		"  react: {enabled: true}\n"
		"  builtin_tools: {enabled: true, load: [shell]}\n"
		"  human_in_the_loop:\n"
		"    enabled: true\n"
		"    ask_human: false\n"
		"    risk_threshold: safe\n"
		"    self_check: {enabled: true, guideline: '先核实部署目标和影响。'}\n"
	)
	model = SelfCheckModel()
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	channel = InteractionChannel()
	try:
		pending = asyncio.create_task(agent.run("deploy", options=RunOptions(interaction_channel=channel)))
		first = await anext(channel)
		assert first["tool_name"] == "shell" and first["self_checked"] is False
		channel.reply_to_request(
			first["request_id"], reply={"approved": False, "self_check_required": True, "decision_source": "strategy"}
		)
		assert await anext(channel) == {
			"type": "request_closed",
			"request_id": first["request_id"],
			"reason": "self_check_required",
		}
		second = await anext(channel)
		assert second["self_checked"] is True
		assert second["explanation"] == "部署修复版本，因为当前版本无法启动，影响是服务会短暂重启。"
		channel.reply_to_request(second["request_id"], reply={"approved": True, "decision_source": "human"})
		assert await asyncio.wait_for(pending, 2) == "finished"
		assert len(executor.commands) == 1 and executor.commands[0][-1] == "deploy" and model.calls == 3
		assert await anext(channel) == {"type": "run_closed"}
	finally:
		await host.close()


class AskHumanModel:
	model = "offline-ask-human"
	tool_name_mapping = None

	def __init__(self):
		self.calls = 0

	async def chat(self, messages, tools=None, *, context=None, **kwargs):
		self.calls += 1
		if self.calls == 1:
			arguments = {"question": "是否继续部署？"}
		elif self.calls == 2:
			tool_message = next(item for item in reversed(messages) if item.get("role") == "tool")
			token = re.search(r"本次自检编号：([0-9a-f]+)", tool_message["content"]).group(1)
			arguments = {"question": "是否继续部署？", "self_check_token": token}
		else:
			return LLMResponse(message=LLMMessage(content="finished"))
		return LLMResponse(
			message=LLMMessage(
				tool_calls=[
					{
						"id": f"ask-{self.calls}",
						"type": "function",
						"function": {"name": "ask_human", "arguments": json.dumps(arguments, ensure_ascii=False)},
					}
				]
			)
		)


async def test_ask_human_self_check_token_round_trip_through_public_host(tmp_path):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, HumanInTheLoopPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "ask-human.yaml"
	path.write_text(
		"name: ask-human\n"
		"runtime: {strategy: react, allowed_capabilities: [human_approval]}\n"
		"plugins:\n"
		"  react: {enabled: true}\n"
		"  human_in_the_loop:\n"
		"    enabled: true\n"
		"    self_check: {enabled: true, guideline: '先确认部署目标和影响。'}\n"
	)
	model = AskHumanModel()
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	channel = InteractionChannel()
	try:
		pending = asyncio.create_task(agent.run("deploy", options=RunOptions(interaction_channel=channel)))
		request = await asyncio.wait_for(anext(channel), 2)
		assert request["type"] == "question" and request["question"] == "是否继续部署？"
		channel.reply_to_request(request["request_id"], reply={"answer": "继续"})
		assert await asyncio.wait_for(pending, 2) == "finished"
		assert model.calls == 3
		assert await anext(channel) == {"type": "run_closed"}
	finally:
		await host.close()
