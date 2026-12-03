"""Public task filtering and cursor traversal across storage backends. 不同存储后端的公开任务过滤与游标遍历。"""

import pytest

from axc_agent_engine.host import InvalidTaskError, TaskPage, TaskQuery, TaskStatus, create_host, task_runtime_plugin
from tests.task_fixtures import contract
from tests.tasks.test_runtime import resources


async def test_task_query_filters_before_pagination_and_does_not_mutate(service):
	await service.submit(contract("parent"), "parent")
	lease = await service.claim("parent", "owner", 1)
	for name in ("a", "b", "c"):
		await service.submit(contract(name, parent_task_id="parent", parent_attempt_id=lease.attempt_id), name)
	before = await service.list_tasks()
	host = create_host(runtime_plugins=(task_runtime_plugin(resources(service.store)),))
	try:
		query = TaskQuery(parent_task_id="parent", statuses=(TaskStatus.READY,), agent_name="worker", limit=2)
		page: TaskPage = await host.tasks.list_tasks(query)
		assert [item.contract.task_id for item in page.items] == ["a", "b"] and page.next_cursor == "b"
		next_page = await host.tasks.list_tasks(query.model_copy(update={"after": page.next_cursor}))
		assert [item.contract.task_id for item in next_page.items] == ["c"] and next_page.next_cursor is None
		assert [item.contract.task_id for item in (await host.tasks.list_tasks(TaskQuery(roots_only=True))).items] == [
			"parent"
		]
		assert (await host.tasks.list_tasks(TaskQuery(agent_name="missing"))).items == ()
		assert len((await host.tasks.list_tasks()).items) == 4
		assert await service.list_tasks() == before
		with pytest.raises(InvalidTaskError):
			await host.tasks.list_tasks({})
	finally:
		await host.close()


@pytest.mark.parametrize(
	"values",
	[
		{"limit": 0},
		{"limit": True},
		{"statuses": ()},
		{"after": "bad/id"},
		{"roots_only": True, "parent_task_id": "parent"},
		{"statuses": ("bogus",)},
	],
)
def test_invalid_query_is_rejected(values):
	with pytest.raises(InvalidTaskError):
		TaskQuery(**values)
