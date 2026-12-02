"""Deterministic provider inputs without replacing runtime behavior. 固定模型输入，不替换运行时行为。"""

import json

from axc_agent_engine.host import LLMMessage, LLMResponse, LLMStreamChunk


def tool(name, arguments, identifier="call"):
	return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


class ScriptedModel:
	model = "scripted-model"
	tool_name_mapping = None

	def __init__(self, replies):
		self.replies = list(replies)
		self.requests = []
		self.closed = False

	async def chat(self, messages, tools=None, **options):
		self.requests.append((messages, tools, options))
		if not self.replies:
			raise AssertionError("Example requested an unexpected model response")
		reply = self.replies.pop(0)
		if isinstance(reply, str):
			return LLMResponse(message=LLMMessage(content=reply))
		return LLMResponse(message=LLMMessage(tool_calls=reply))

	async def stream(self, messages, tools=None, **options):
		reply = await self.chat(messages, tools, **options)
		for index, call in enumerate(reply.message.tool_calls):
			yield LLMStreamChunk(tool_call_delta={"index": index, **call})
		yield LLMStreamChunk(
			content_delta=reply.message.content, finish_reason="tool_calls" if reply.message.tool_calls else "stop"
		)

	async def ask(self, prompt, **options):
		return (await self.chat([{"role": "user", "content": prompt}], **options)).message.content

	async def close(self):
		self.closed = True


class DiscussionModel(ScriptedModel):
	def __init__(self, replies):
		super().__init__(replies)
		self.assignments = 0

	async def chat(self, messages, tools=None, **options):
		self.requests.append((messages, tools, options))
		assert any(item["function"]["name"] == "submit_task_result" for item in tools)
		output = "讨论候选已完成"
		if "项目管理者" in messages[0]["content"]:
			output = (
				{"action": "stop"}
				if self.assignments
				else {
					"action": "assign",
					"agent_name": "developer",
					"objective": "给出可运行的接口方案",
				}
			)
			self.assignments += 1
		return LLMResponse(
			message=LLMMessage(
				tool_calls=[
					tool(
						"submit_task_result",
						{"output": output, "completed_requirements": ["topic"]},
					)
				]
			)
		)

	async def ask(self, prompt, **options):
		return "NO"
