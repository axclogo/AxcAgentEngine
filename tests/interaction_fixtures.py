"""Direct tool tests claim an isolated channel without an Agent. 直接工具测试领取独立通道，不伪造 Agent 生命周期。"""

import asyncio

from axc_agent_engine.extensions.interaction import InteractionChannel


def interaction_channel() -> InteractionChannel:
	channel = InteractionChannel()
	channel._bind_run("test-run")
	return channel


async def no_interaction(channel: InteractionChannel) -> bool:
	try:
		await asyncio.wait_for(anext(channel), 0.001)
	except TimeoutError:
		return True
	return False
