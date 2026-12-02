"""Failed startup and cleanup retain ownership and every error. 启动和清理失败保留所有权及所有错误。"""

import asyncio

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.host import MCPPlugin
from axc_agent_engine.plugins.general.integration.mcp.host import MCPConnection


class FatalFailure(BaseException):
	pass


def leaves(error):
	if isinstance(error, BaseExceptionGroup):
		return [leaf for child in error.exceptions for leaf in leaves(child)]
	return [error]


async def test_rejected_connection_cleanup_failure_is_reported_and_retryable(monkeypatch):
	original, cleanup = FatalFailure("startup fatal"), OSError("close failed")

	class Connection:
		attempts = 0

		def __init__(self, config):
			pass

		async def connect(self):
			raise original

		async def close(self):
			self.attempts += 1
			if self.attempts == 1:
				raise cleanup

	monkeypatch.setattr("axc_agent_engine.plugins.general.integration.mcp.plugin.MCPConnection", Connection)
	plugin = MCPPlugin()
	plugin.initialize({"servers": [{"name": "broken"}]}, PluginContext())
	with pytest.raises(BaseExceptionGroup) as caught:
		await plugin.on_execution_start(None)
	assert leaves(caught.value) == [original, cleanup]
	assert plugin._connections["broken"].attempts == 1
	assert not plugin.health()["broken"]["connected"]
	with pytest.raises(RuntimeError, match="cleanup is incomplete"):
		await plugin.on_execution_start(None)
	await plugin.close()
	assert plugin._connections == {}


@pytest.mark.parametrize(
	"failure",
	[
		FatalFailure("owner fatal"),
		RuntimeError("owner failure"),
		TimeoutError("provider timeout"),
		asyncio.CancelledError(),
	],
)
async def test_owner_failure_always_resolves_readiness(monkeypatch, failure):
	async def terminate(self, ready):
		raise failure

	monkeypatch.setattr(MCPConnection, "_own_session", terminate)
	connection = MCPConnection({"connect_timeout": 30})
	with pytest.raises(type(failure)) as caught:
		await asyncio.wait_for(connection.connect(), 0.5)
	if not isinstance(failure, asyncio.CancelledError):
		assert caught.value is failure
	assert connection._owner is None


async def test_owner_return_without_ready_is_an_explicit_startup_error(monkeypatch):
	async def terminate(self, ready):
		return

	monkeypatch.setattr(MCPConnection, "_own_session", terminate)
	connection = MCPConnection({"connect_timeout": 30})
	with pytest.raises(RuntimeError, match="before readiness"):
		await asyncio.wait_for(connection.connect(), 0.5)
	assert connection._owner is None


@pytest.mark.parametrize("cleanup", [OSError("owner cleanup failed"), TimeoutError("owner cleanup failed")])
async def test_timeout_does_not_hide_owner_cleanup_failure(monkeypatch, cleanup):

	async def terminate(self, ready):
		try:
			await asyncio.Event().wait()
		finally:
			raise cleanup

	monkeypatch.setattr(MCPConnection, "_own_session", terminate)
	connection = MCPConnection({"connect_timeout": 0.01})
	with pytest.raises(ExceptionGroup) as caught:
		await connection.connect()
	assert isinstance(leaves(caught.value)[0], TimeoutError)
	assert leaves(caught.value)[1] is cleanup
	assert connection._owner is not None and connection._owner.done()
	with pytest.raises(OSError, match="owner cleanup"):
		await connection.close()


async def test_cancelled_close_retains_live_owner_until_retry(monkeypatch):
	closing, release = asyncio.Event(), asyncio.Event()

	async def own(self, ready):
		ready.set_result(object())
		await self._stop.wait()
		closing.set()
		await release.wait()

	monkeypatch.setattr(MCPConnection, "_own_session", own)
	connection = MCPConnection({})
	await connection.connect()
	owner = connection._owner
	pending = asyncio.create_task(connection.close())
	await closing.wait()
	pending.cancel()
	with pytest.raises(asyncio.CancelledError):
		await pending
	assert connection._owner is owner and not owner.done()
	release.set()
	await connection.close()
	assert owner.done() and connection._owner is None


async def test_startup_inside_unrelated_exception_handler_does_not_cleanup_success(monkeypatch):
	class Connection:
		closed = False

		def __init__(self, config):
			pass

		async def connect(self):
			pass

		async def list_tools(self):
			return []

		async def close(self):
			self.closed = True

	monkeypatch.setattr("axc_agent_engine.plugins.general.integration.mcp.plugin.MCPConnection", Connection)
	plugin = MCPPlugin()
	plugin.initialize({"servers": [{"name": "healthy"}]}, PluginContext())
	try:
		raise ValueError("unrelated")
	except ValueError:
		await plugin.on_execution_start(None)
	assert plugin.health()["healthy"]["connected"]
	assert not plugin._connections["healthy"].closed
	await plugin.close()


@pytest.mark.parametrize("mode", ["deadline", "suppressed", "provider", "cleanup"])
async def test_call_deadline_rejects_late_success_and_keeps_provider_timeout_cause(monkeypatch, mode):
	from mcp.types import CallToolResult, TextContent

	from axc_agent_engine.plugins.general.integration.mcp.host import MCPTransportError

	original = TimeoutError("provider operation or cleanup timed out")
	calls = []

	class Session:
		async def call_tool(self, name, arguments):
			calls.append(name)
			if mode == "provider":
				raise original
			try:
				await asyncio.Event().wait()
			except asyncio.CancelledError:
				if mode == "cleanup":
					raise original
				if mode != "suppressed":
					raise
			return CallToolResult(content=[TextContent(type="text", text="too late")])

	async def own(self, ready):
		ready.set_result(Session())
		await self._stop.wait()

	monkeypatch.setattr(MCPConnection, "_own_session", own)
	connection = MCPConnection({"call_timeout": 0.01})
	try:
		with pytest.raises(MCPTransportError) as error:
			await connection.call_tool("write", {})
		if mode in {"provider", "cleanup"}:
			assert error.value.__cause__ is original
		else:
			assert "MCP request exceeded" in str(error.value.__cause__)
		assert calls == ["write"] and connection._owner is None
	finally:
		await connection.close()


async def test_request_deadline_and_owner_cleanup_timeout_are_both_reported(monkeypatch):
	cleanup = TimeoutError("transport shutdown timed out")

	class Session:
		async def call_tool(self, name, arguments):
			await asyncio.Event().wait()

	async def own(self, ready):
		ready.set_result(Session())
		try:
			await self._stop.wait()
		finally:
			raise cleanup

	monkeypatch.setattr(MCPConnection, "_own_session", own)
	connection = MCPConnection({"call_timeout": 0.01})
	with pytest.raises(ExceptionGroup) as caught:
		await connection.call_tool("write", {})
	operation, closing = leaves(caught.value)
	assert "MCP request exceeded" in str(operation)
	assert closing is cleanup
	with pytest.raises(TimeoutError) as repeated:
		await connection.close()
	assert repeated.value is cleanup
