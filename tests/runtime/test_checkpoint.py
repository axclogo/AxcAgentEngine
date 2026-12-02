"""Tests for durable execution checkpoint primitives."""

from __future__ import annotations

import pytest

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions.checkpoint import Checkpoint, CheckpointStatus
from axc_agent_engine.host import CheckpointStore


async def test_save_and_get_latest_checkpoint():
	store = InMemoryCheckpointStore()
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=1, state={"round": 1}))
	await store.save_checkpoint(
		Checkpoint(run_id="run-1", sequence=2, status=CheckpointStatus.COMPLETED, state={"round": 2})
	)

	latest = await store.find_latest_checkpoint("run-1")

	assert latest is not None
	assert latest.sequence == 2
	assert latest.status == CheckpointStatus.COMPLETED
	assert latest.state == {"round": 2}


async def test_list_is_sorted_by_sequence():
	store = InMemoryCheckpointStore()
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=3))
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=1))
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=2))

	items = await store.list_checkpoints("run-1")

	assert [item.sequence for item in items] == [1, 2, 3]


async def test_limits_checkpoints_per_run():
	store = InMemoryCheckpointStore(max_checkpoints_per_run=2)
	for seq in range(4):
		await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=seq))

	items = await store.list_checkpoints("run-1")

	assert [item.sequence for item in items] == [2, 3]


async def test_limits_run_count_lru():
	store = InMemoryCheckpointStore(max_runs=2)
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=1))
	await store.save_checkpoint(Checkpoint(run_id="run-2", sequence=1))
	await store.find_latest_checkpoint("run-1")
	await store.save_checkpoint(Checkpoint(run_id="run-3", sequence=1))

	assert await store.find_latest_checkpoint("run-1") is not None
	assert await store.find_latest_checkpoint("run-2") is None
	assert await store.find_latest_checkpoint("run-3") is not None


async def test_delete_run_and_stats():
	store = InMemoryCheckpointStore()
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=1))
	await store.save_checkpoint(Checkpoint(run_id="run-2", sequence=1))
	await store.delete_run("run-1")

	assert await store.find_latest_checkpoint("run-1") is None
	assert store.get_stats().runs == 1
	assert store.get_stats().checkpoints == 1


async def test_checkpoint_filters_and_unbounded_limits():
	store = InMemoryCheckpointStore(max_runs=None, max_checkpoints_per_run=None)
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=1, status=CheckpointStatus.RUNNING, kind="round"))
	await store.save_checkpoint(Checkpoint(run_id="run-1", sequence=2, status=CheckpointStatus.COMPLETED, kind="por"))
	await store.save_checkpoint(Checkpoint(run_id="run-2", sequence=1, status=CheckpointStatus.FAILED, kind="round"))
	assert await store.find_latest_checkpoint("missing") is None
	assert await store.list_checkpoints("missing") == []
	assert await store.list_runs(status=CheckpointStatus.COMPLETED) == ["run-1"]
	assert await store.list_runs(kind="round") == ["run-2"]
	assert await store.list_runs(status=CheckpointStatus.RUNNING) == []
	assert len(await store.list_checkpoints("run-1")) == 2


async def test_requires_run_id():
	store = InMemoryCheckpointStore()
	with pytest.raises(ValueError, match="run_id"):
		await store.save_checkpoint(Checkpoint(run_id="", sequence=1))


def test_checkpoint_protocol_compliance():
	store = InMemoryCheckpointStore()
	assert isinstance(store, CheckpointStore)


def test_checkpoint_to_dict():
	checkpoint = Checkpoint(run_id="run-1", sequence=1, state={"k": {"nested": 1}}, metadata={"m": {"nested": 1}})
	data = checkpoint.to_dict()
	assert data["run_id"] == "run-1"
	assert data["sequence"] == 1
	assert data["state"] == {"k": {"nested": 1}}

	checkpoint.state["k"]["nested"] = 2
	checkpoint.metadata["m"]["nested"] = 2

	assert data["state"] == {"k": {"nested": 1}}
	assert data["metadata"] == {"m": {"nested": 1}}


def test_checkpoint_copies_state_and_metadata_on_create():
	state = {"k": {"nested": 1}}
	metadata = {"m": {"nested": 1}}
	checkpoint = Checkpoint(run_id="run-1", sequence=1, state=state, metadata=metadata)

	state["k"]["nested"] = 2
	metadata["m"]["nested"] = 2

	assert checkpoint.state == {"k": {"nested": 1}}
	assert checkpoint.metadata == {"m": {"nested": 1}}


async def test_store_owns_saved_history_and_returns_detached_cuts():
	store = InMemoryCheckpointStore()
	cut = Checkpoint(run_id="original", state={"fork_state": {"plugin": ["original"]}})
	await store.save_checkpoint(cut)
	history = await store.list_checkpoints("original")
	latest = await store.find_latest_checkpoint("original")
	for caller_copy in (cut, latest, history[0]):
		caller_copy.state["fork_state"]["plugin"].clear()
	assert (await store.find_latest_checkpoint("original")).state["fork_state"] == {"plugin": ["original"]}


async def test_required_checkpoint_lookup_reports_missing_run_and_returns_detached_data():
	from axc_agent_engine.host import NotFoundError

	store = InMemoryCheckpointStore()
	with pytest.raises(NotFoundError, match="missing-run"):
		await store.get_latest_checkpoint("missing-run")
	assert await store.find_latest_checkpoint("missing-run") is None
	checkpoint = Checkpoint(run_id="run", state={"value": [1]})
	await store.save_checkpoint(checkpoint)
	loaded = await store.get_latest_checkpoint("run")
	loaded.state["value"].append(2)
	assert (await store.get_latest_checkpoint("run")).state == {"value": [1]}


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
@pytest.mark.parametrize("parameter", ["max_runs", "max_checkpoints_per_run"])
def test_retention_limits_require_positive_integer_or_explicit_none(parameter, value):
	from axc_agent_engine.host import InvalidArgumentError

	with pytest.raises(InvalidArgumentError, match=parameter):
		InMemoryCheckpointStore(**{parameter: value})


async def test_checkpoint_status_filter_is_enum_and_serialization_is_explicit():
	from axc_agent_engine.host import CheckpointData, CheckpointStoreStats, InvalidArgumentError

	store = InMemoryCheckpointStore(max_runs=None, max_checkpoints_per_run=None)
	checkpoint = Checkpoint(run_id="run", status=CheckpointStatus.COMPLETED, state={"output": "delivered"})
	wire: CheckpointData = checkpoint.to_dict()
	assert wire["status"] == "completed"
	await store.save_checkpoint(Checkpoint.from_dict(wire))
	assert await store.list_runs(status=CheckpointStatus.COMPLETED) == ["run"]
	stats: CheckpointStoreStats = store.get_stats()
	assert stats.runs == 1 and stats.max_runs is None and stats.max_checkpoints_per_run is None
	with pytest.raises(InvalidArgumentError, match="CheckpointStatus"):
		await store.list_runs(status="completed")
	with pytest.raises(InvalidArgumentError, match="serialized checkpoint"):
		Checkpoint.from_dict({**wire, "status": "unknown"})


@pytest.mark.parametrize(
	"method", ["find_latest_checkpoint", "get_latest_checkpoint", "list_checkpoints", "delete_run"]
)
async def test_checkpoint_run_queries_reject_empty_identity(method):
	from axc_agent_engine.host import InvalidArgumentError

	with pytest.raises(InvalidArgumentError, match="run_id"):
		await getattr(InMemoryCheckpointStore(), method)("")


@pytest.mark.parametrize("change", [{"status": "completed"}, {"state": []}, {"sequence": -1}, {"run_id": ""}])
def test_checkpoint_constructor_rejects_invalid_public_fields(change):
	from axc_agent_engine.host import InvalidArgumentError

	with pytest.raises(InvalidArgumentError, match="Checkpoint"):
		Checkpoint(**{"run_id": "run", **change})


def test_serialized_checkpoint_cannot_invent_missing_identity_or_ignore_extra_fields():
	from axc_agent_engine.host import InvalidArgumentError

	wire = Checkpoint(run_id="run").to_dict()
	for malformed in ({key: value for key, value in wire.items() if key != "id"}, {**wire, "extra": True}):
		with pytest.raises(InvalidArgumentError, match="exactly"):
			Checkpoint.from_dict(malformed)
