"""Recoverable ownership for failed synchronous composition. 同步装配失败时可回收的资源归属。"""

from axc_agent_engine.extensions.errors import HostActionRequiredError
from axc_agent_engine.kernel import Kernel


class RuntimeInitializationError(HostActionRequiredError):
	"""Retain failed setup resources until the host awaits close. 保留失败装配资源，直到宿主等待关闭。"""

	def __init__(self, original: BaseException, kernel: Kernel) -> None:
		super().__init__(f"Runtime initialization failed: {original}; await error.close() to finish cleanup")
		self.original = original
		self.kernel = kernel

	async def close(self) -> None:
		await self.kernel.close()
