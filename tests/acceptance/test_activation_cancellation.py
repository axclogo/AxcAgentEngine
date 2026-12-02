"""Cancel real plugin activation and reuse the runtime after rollback. 取消真实插件激活，回滚后重用运行时。"""

import asyncio

import pytest

from axc_agent_engine.host import AgentModels
from axc_agent_engine.kernel import Plugin
from tests.acceptance.test_plugin_lifecycle import (
	JOURNAL,
	FileJournal,
	ToolConversation,
	agent_host,
	create_runtime_kernel,
	journal_plugin,
)


def interrupted_plugin(directory, journal, started, failure):
	descriptor = journal_plugin(directory, journal)

	async def setup(scope):
		descriptor.setup(scope)
		started.set()
		try:
			await asyncio.Future()
		except asyncio.CancelledError:
			if failure == "return":
				return
			raise
		finally:
			if isinstance(failure, OSError):
				raise failure

	return Plugin(descriptor.manifest, setup, services=descriptor.services)


def error_leaves(error):
	if isinstance(error, BaseExceptionGroup):
		return [leaf for child in error.exceptions for leaf in error_leaves(child)]
	return [error]


async def reuse_through_agent(directory, parent):
	journal = FileJournal(directory / "replacement.txt")
	await parent.mount((journal_plugin(directory, journal),))
	host, template = agent_host(directory, parent, [])
	try:
		agent = await template.instantiate(models=AgentModels(default=ToolConversation()))
		assert await agent.run("after cancellation") == "recorded:after cancellation"
	finally:
		await host.close()
		await parent.close()
	assert journal.file.closed
	assert (directory / "replacement.txt").read_text() == "after cancellation\n"


@pytest.mark.parametrize("mode", ["cancel", "return", "oserror", "timeout"])
@pytest.mark.parametrize("rollback_fails", [False, True])
async def test_cancelled_activation_preserves_cleanup_and_allows_public_reassembly(tmp_path, mode, rollback_fails):
	parent = create_runtime_kernel()
	started = asyncio.Event()
	failure = OSError("setup cleanup") if mode == "oserror" else TimeoutError("setup timeout cleanup")
	failure = mode if mode in {"cancel", "return"} else failure
	journal = FileJournal(tmp_path / "interrupted.txt", close_failures=int(rollback_fails))
	operation = asyncio.create_task(parent.mount((interrupted_plugin(tmp_path, journal, started, failure),)))
	await started.wait()
	operation.cancel()
	expected = (
		BaseExceptionGroup
		if rollback_fails
		else type(failure)
		if isinstance(failure, OSError)
		else asyncio.CancelledError
	)
	with pytest.raises(expected) as caught:
		await operation
	leaves = error_leaves(caught.value)
	if isinstance(failure, OSError):
		assert failure in leaves
	else:
		assert any(isinstance(error, asyncio.CancelledError) for error in leaves)
	assert journal.close_calls == 1
	assert journal.file.closed is not rollback_fails
	with pytest.raises(LookupError):
		parent.require(JOURNAL)
	if rollback_fails:
		assert any(str(error) == "journal flush temporarily unavailable" for error in leaves)
		await parent.close()
		assert journal.file.closed and journal.close_calls == 2
		parent = create_runtime_kernel()
	await reuse_through_agent(tmp_path, parent)


async def test_cancellation_during_failed_activation_rollback_preserves_error_and_file_ownership(tmp_path):
	parent = create_runtime_kernel()
	journal = FileJournal(tmp_path / "rollback.txt")
	descriptor = journal_plugin(tmp_path, journal)
	started, release = asyncio.Event(), asyncio.Event()
	original = OSError("initialization failed before rollback")

	async def dispose():
		started.set()
		await release.wait()
		await journal.close()

	def setup(scope):
		scope.provide(JOURNAL, journal)
		scope.defer(dispose)
		raise original

	operation = asyncio.create_task(parent.mount((Plugin(descriptor.manifest, setup, descriptor.services),)))
	await started.wait()
	operation.cancel()
	with pytest.raises(BaseExceptionGroup) as caught:
		await operation
	leaves = error_leaves(caught.value)
	assert original in leaves
	assert any(isinstance(error, asyncio.CancelledError) for error in leaves)
	assert not journal.file.closed
	with pytest.raises(LookupError):
		parent.require(JOURNAL)
	release.set()
	await parent.close()
	assert journal.file.closed and journal.close_calls == 1
	await reuse_through_agent(tmp_path, create_runtime_kernel())
