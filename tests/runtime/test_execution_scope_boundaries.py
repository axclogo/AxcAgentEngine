"""Permit ownership does not carry task identity. 配额所有权不携带任务身份。"""

import asyncio

import pytest

from axc_agent_engine.plugin_support.execution_slots import current_permit_scope, permit_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import execution_scope, task_execution_scope


def test_generic_permit_scope_has_no_task_identity():
	with permit_scope():
		scope = current_permit_scope()
		assert scope is not None and not hasattr(scope, "task_id")
		assert execution_scope() is None
	assert current_permit_scope() is None


def test_nested_task_scope_restores_identity_and_permits_after_error():
	with task_execution_scope("parent"):
		parent = current_permit_scope()
		with pytest.raises(RuntimeError, match="nested"), task_execution_scope("child"):
			assert execution_scope().task_id == "child"
			assert current_permit_scope() is not parent
			raise RuntimeError("nested")
		assert execution_scope().task_id == "parent"
		assert current_permit_scope() is parent
	assert execution_scope() is None and current_permit_scope() is None


async def test_concurrent_task_cancellation_does_not_replace_parent_scope():
	entered = asyncio.Event()

	async def child():
		with task_execution_scope("child"):
			assert execution_scope().task_id == "child"
			assert current_permit_scope() is not parent
			entered.set()
			await asyncio.Event().wait()

	with task_execution_scope("parent"):
		parent = current_permit_scope()
		pending = asyncio.create_task(child())
		await entered.wait()
		pending.cancel()
		with pytest.raises(asyncio.CancelledError):
			await pending
		assert execution_scope().task_id == "parent"
		assert current_permit_scope() is parent
	assert execution_scope() is None and current_permit_scope() is None
