"""Real SQLite failure boundaries and connection cleanup. 真实 SQLite 失败边界与连接回收。"""

import sqlite3

import pytest

from axc_agent_engine.host import HostActionRequiredError, InvalidArgumentError, SQLiteTaskStore


@pytest.mark.parametrize("path", [":memory:", "", "  "])
def test_sqlite_requires_an_explicit_persistent_path(path):
	with pytest.raises(InvalidArgumentError, match="persistent file"):
		SQLiteTaskStore(path)


async def test_sqlite_missing_directory_and_uninitialized_store_fail_explicitly_then_recover(tmp_path):
	path = tmp_path / "missing" / "tasks.sqlite"
	store = SQLiteTaskStore(path)
	with pytest.raises(HostActionRequiredError, match="tasks.sqlite") as failure:
		await store.initialize()
	assert isinstance(failure.value.__cause__, sqlite3.OperationalError)
	path.parent.mkdir()
	with pytest.raises(HostActionRequiredError, match="tasks.sqlite"):
		await store.read("scope", lambda tx: tx.tasks())
	assert not path.exists()
	await store.initialize()
	assert await store.read("scope", lambda tx: tx.tasks()) == []


async def test_sqlite_failed_initialize_and_host_callback_close_actual_connections(tmp_path, monkeypatch):
	path = tmp_path / "tasks.sqlite"
	connection = sqlite3.connect(path)
	connection.execute("CREATE TABLE task_records (wrong TEXT)")
	connection.close()
	connections = []
	connect = sqlite3.connect

	def track_connection(*args, **kwargs):
		connection = connect(*args, check_same_thread=False, **kwargs)
		connections.append(connection)
		return connection

	monkeypatch.setattr(sqlite3, "connect", track_connection)
	store = SQLiteTaskStore(path)
	with pytest.raises(HostActionRequiredError, match="tasks.sqlite") as failure:
		await store.initialize()
	assert isinstance(failure.value.__cause__, sqlite3.OperationalError)
	with pytest.raises(sqlite3.ProgrammingError, match="closed"):
		connections[-1].execute("SELECT 1")
	connection = connect(path)
	connection.execute("DROP TABLE task_records")
	connection.close()
	await store.initialize()
	original = RuntimeError("Host callback failed")

	def fail(transaction):
		raise original

	with pytest.raises(RuntimeError) as failure:
		await store.transact("scope", fail)
	assert failure.value is original
	with pytest.raises(sqlite3.ProgrammingError, match="closed"):
		connections[-1].execute("SELECT 1")
	assert await store.read("scope", lambda tx: tx.tasks()) == []
