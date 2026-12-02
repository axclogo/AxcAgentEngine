"""Separate processes compete over persisted task ownership. 独立进程竞争持久任务所有权。"""

import asyncio
import sys

from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, TaskStatus
from tests.task_fixtures import contract


async def test_independent_processes_cannot_claim_the_same_task(tmp_path):
	path = tmp_path / "tasks.sqlite"
	store = SQLiteTaskStore(path)
	await store.initialize()
	await RequirementService(store, "project").create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	await TaskService(store, "project").submit(contract(), "key")
	code = """
import asyncio, sys
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
async def main():
    service = TaskService(SQLiteTaskStore(sys.argv[1]), 'project')
    try:
        await service.claim('task', sys.argv[2], 1)
    except TaskError:
        print('conflict')
    else:
        print('claimed')
asyncio.run(main())
"""
	processes = await asyncio.gather(
		*[
			asyncio.create_subprocess_exec(
				sys.executable,
				"-c",
				code,
				str(path),
				f"worker-{i}",
				stdout=asyncio.subprocess.PIPE,
				stderr=asyncio.subprocess.PIPE,
			)
			for i in range(2)
		]
	)
	outputs = await asyncio.gather(*[process.communicate() for process in processes])
	assert [process.returncode for process in processes] == [0, 0], outputs
	assert sorted(out.decode().strip() for out, _ in outputs) == ["claimed", "conflict"]
	reopened = TaskService(SQLiteTaskStore(path), "project")
	assert (await reopened.get("task")).status == TaskStatus.RUNNING
	assert [event.sequence for event in await reopened.events("task")] == [1, 2]


async def test_process_death_after_write_intent_requires_reconciliation(tmp_path, monkeypatch):
	path, output = tmp_path / "tasks.sqlite", tmp_path / "external-effect.txt"
	store = SQLiteTaskStore(path)
	await store.initialize()
	await RequirementService(store, "project").create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	await TaskService(store, "project").submit(contract(), "root")
	code = """
import asyncio, os, sys
from pathlib import Path
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
async def main():
    service = TaskService(SQLiteTaskStore(sys.argv[1]), 'project')
    lease = await service.claim('task', 'crashed-worker', 1)
    record = await service.get('task')
    await TaskBinding(record.contract, lease, service, 'required').begin_write('external_write', {})
    Path(sys.argv[2]).write_text('effect happened before acknowledgement')
    os._exit(23)
asyncio.run(main())
"""
	process = await asyncio.create_subprocess_exec(sys.executable, "-c", code, str(path), str(output))
	assert await process.wait() == 23
	from types import SimpleNamespace

	from axc_agent_engine.adapters.storage import sqlite_tasks

	reopened = TaskService(SQLiteTaskStore(path), "project")
	expires = (await reopened.get("task")).attempts[-1].lease_until
	monkeypatch.setattr(sqlite_tasks, "time", SimpleNamespace(time=lambda: expires + 1))
	recovered = await reopened.recover()
	assert len(recovered) == 1 and recovered[0].status == TaskStatus.BLOCKED
	assert recovered[0].attempts[-1].effects[0].status == "in_flight"
	assert output.read_text() == "effect happened before acknowledgement"
	resolved = await reopened.resolve("task", recovered[0].state_version, "stop_with_known_effects")
	assert resolved.status == TaskStatus.FAILED
	assert len(resolved.attempts) == 1
