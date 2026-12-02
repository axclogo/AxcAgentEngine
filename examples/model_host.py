"""Read model credentials in host code. 在宿主代码中读取模型凭据。"""

import os

from axc_agent_engine.host import AgentModels, LLMConfig, OpenAIClient


def model_from_environment() -> AgentModels:
	return AgentModels(
		default=OpenAIClient(
			LLMConfig(
				base_url=os.environ["AXC_LLM_BASE_URL"],
				api_key=os.environ["AXC_LLM_API_KEY"],
				model=os.environ["AXC_LLM_MODEL"],
			)
		)
	)
