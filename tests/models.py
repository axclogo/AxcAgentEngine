"""Text scripts used by test hosts implement the typed model protocol. 测试宿主将文本脚本装配为类型化模型。"""

from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse


class TextProvider:
	model = "scripted-text"
	tool_name_mapping = None

	def __init__(self, script):
		self.ask = script

	async def chat(self, messages, *, context=None, **kwargs):
		return LLMResponse(message=LLMMessage(content=await self.ask(messages[0]["content"], **kwargs)))


def scripted_text_model(cls):
	async def chat(self, messages, *, context=None, **kwargs):
		return LLMResponse(message=LLMMessage(content=await self.ask(messages[0]["content"], **kwargs)))

	cls.chat = chat
	return cls


class ObservationProvider:
	model = "observation"
	tool_name_mapping = None

	async def chat(self, messages, *, context=None, **kwargs):
		import json

		prompt = messages[0]["content"]
		failed = "执行状态：failed" in prompt or "执行状态：StepStatus.FAILED" in prompt
		finished = "剩余步骤数：0" in prompt and not failed
		return LLMResponse(
			message=LLMMessage(
				content=json.dumps(
					{
						"step_ok": not failed,
						"goal_achieved": finished,
						"action": "replan" if failed else "done" if finished else "continue",
					}
				)
			)
		)
