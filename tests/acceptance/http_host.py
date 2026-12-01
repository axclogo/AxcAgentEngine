"""Real loopback HTTP boundaries for application acceptance. 应用验收使用真实回环 HTTP 边界。"""

import asyncio
import socket
from contextlib import asynccontextmanager

import uvicorn


@asynccontextmanager
async def serve(app):
	with socket.socket() as listener:
		listener.bind(("127.0.0.1", 0))
		port = listener.getsockname()[1]
		server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
		task = asyncio.create_task(server.serve(sockets=[listener]))
		try:
			async with asyncio.timeout(10):
				while not server.started:
					if task.done():
						await task
						raise RuntimeError("HTTP acceptance server stopped before startup")
					await asyncio.sleep(0.01)
			yield f"http://127.0.0.1:{port}"
		finally:
			server.should_exit = True
			await asyncio.wait_for(task, 10)
