"""Read transactions and scheduler cursors preserve storage isolation. 读取事务与调度游标保持存储隔离。"""

import asyncio
import sqlite3
from contextlib import closing

import pytest

from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskRecord, TaskStatus
from tests.task_fixtures import contract


async def test_status_pages_do_not_scan_completed_history(service, monkeypatch):
	def seed(tx):
		for i in range(207):
			tx.save_task(TaskRecord(contract=contract(f"task-{i:04}"), state_version=1, status=TaskStatus.READY))

	await service.store.transact("project", seed)
	from axc_agent_engine.plugins.runtime.task_runtime.domain.storage import RecordTransaction

	monkeypatch.setattr(RecordTransaction, "tasks", lambda _: pytest.fail("unbounded historical scan"))
	rows = [row async for row in service.iter_tasks(("ready",))]
	assert [r.contract.task_id for r in rows] == [f"task-{i:04}" for i in range(207)]
	assert await service.store.read("other-scope", lambda tx: tx.select_tasks(("ready",))) == []
	assert await service.store.read("project", lambda tx: tx.select_tasks(("accepted",))) == []


@pytest.mark.parametrize("limit", [0, -1, 1001, True, 1.5])
async def test_invalid_page_limits_are_rejected(store, limit):
	with pytest.raises(ValueError):
		await store.read("project", lambda tx: tx.select_tasks(("ready",), limit=limit))


async def test_read_transaction_cannot_commit_mutation(service):
	await service.submit(contract(), "root")
	before = await service.get("task")
	with pytest.raises((RuntimeError, sqlite3.OperationalError)):
		await service.store.read("project", lambda tx: tx.save_task(before.model_copy(update={"state_version": 2})))
	assert await service.get("task") == before
	assert len(await service.events("task")) == 1


async def test_sqlite_reader_does_not_acquire_writer_lock(tmp_path):
	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	writer = sqlite3.connect(store.path)
	writer.execute("BEGIN IMMEDIATE")
	try:
		assert await asyncio.wait_for(store.read("project", lambda tx: tx.select_tasks(("ready",))), 1) == []
	finally:
		writer.rollback()
		writer.close()
	await store.initialize()
	with closing(sqlite3.connect(store.path)) as connection:
		assert any(row[1] == "task_status" for row in connection.execute("PRAGMA index_list(task_records)"))


async def test_event_cursor_is_exclusive_and_supports_empty_tail(service):
	await service.submit(contract(), "root")
	events = await service.events("task")
	assert len(events) == 1
	assert await service.events("task", after_sequence=events[-1].sequence) == []
