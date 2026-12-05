"""Shared editor commands, atomicity and durable undo. 共享编辑命令、原子性与持久撤销。"""

import json
import sqlite3
from contextlib import closing

import jsonpatch
import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from axc_agent_engine.host import NotFoundError, StateConflictError
from axc_agent_engine.plugins.media.media_processing.host import MediaTrack, Timeline, TimelineClip
from axc_agent_engine.plugins.video.video_project.host import (
	Asset,
	EditCommand,
	EditReceipt,
	EditState,
	Project,
	ProjectEditingPort,
	SQLiteProjectStore,
	editing_protocol,
)


def project():
	return Project(
		id="film",
		title="Film",
		assets=(Asset(id="source", kind="video", path="source.mp4", sha256="0" * 64, source="host"),),
		edit_timeline=Timeline(
			duration=1,
			tracks=(MediaTrack(id="V1", kind="video"), MediaTrack(id="V2", kind="video", order=1)),
			clips=(TimelineClip(id="C1", track_id="V1", kind="video", source="source", start=0, duration=0.5),),
		),
	)


def command(identifier, revision, patch=None, **options):
	return EditCommand(
		command_id=identifier,
		project_id="film",
		expected_revision=revision,
		actor=options.pop("actor", "human"),
		action=options.pop("action", "apply"),
		patch=patch or (),
		target_command_id=options.pop("target", None),
		**options,
	)


def replace(path, value):
	return {"op": "replace", "path": path, "value": value}


@pytest.fixture
def store(tmp_path):
	instance = SQLiteProjectStore(tmp_path / "project.db")
	instance.save(project(), 0)
	try:
		yield instance
	finally:
		instance.close()


def test_atomic_batch_and_canonical_receipt(store):
	before = store.read("film").project.model_dump(mode="json")
	patch = [{"op": "test", "path": "/edit_timeline/clips/0/id", "value": "C1"}]
	patch += [
		replace(f"/edit_timeline/clips/0/{key}", value)
		for key, value in (
			("source_start", 0.1),
			("duration", 0.2),
			("start", 0.2),
			("volume", 0),
			("track_id", "V2"),
		)
	]
	receipt = store.edit(command("agent-batch", 1, patch, actor="agent:editor"))
	after = store.read("film").project.model_dump(mode="json")
	assert jsonpatch.apply_patch(before, list(receipt.patch)) == after
	assert jsonpatch.apply_patch(after, list(receipt.inverse)) == before
	assert receipt.revision == 2 and store.history("film") == (1, 2)
	assert isinstance(store, ProjectEditingPort)
	assert EditReceipt.model_validate_json(receipt.model_dump_json()) == receipt
	state = store.edit_state("film")
	assert EditState.model_validate_json(state.model_dump_json()) == state
	assert state.undo_command_id == "agent-batch" and state.redo_command_id is None


def test_shared_undo_redo_preserves_human_work_and_restarts(store, tmp_path):
	store.edit(command("agent", 1, [replace("/title", "Agent")], actor="agent"))
	store.edit(command("human", 2, [replace("/script", "Human text")]))
	with pytest.raises(StateConflictError, match="history head"):
		store.edit(command("wrong-undo", 3, action="undo", target="agent"))
	assert store.read("film").project.script == "Human text"
	store.edit(command("u-human", 3, action="undo", target="human"))
	store.edit(command("u-agent", 4, action="undo", target="agent"))
	assert store.read("film").project == project()
	reopened = SQLiteProjectStore(tmp_path / "project.db")
	try:
		assert reopened.edit_state("film").redo_command_id == "agent"
		reopened.edit(command("r-agent", 5, action="redo", target="agent"))
		reopened.edit(command("r-human", 6, action="redo", target="human"))
		assert reopened.read("film").project.script == "Human text"
		assert reopened.read("film").project.title == "Agent"
		assert reopened.edit_state("film").undo_command_id == "human"
	finally:
		reopened.close()


def test_idempotency_conflicts_and_history_paging(store):
	request = command("a", 1, [replace("/title", "A")])
	receipt = store.edit(request)
	store.edit(command("b", 2, [replace("/title", "B")]))
	assert store.edit(request) == receipt
	with pytest.raises(StateConflictError, match="different request"):
		store.edit(command("a", 1, [replace("/title", "Other")]))
	with pytest.raises(StateConflictError, match="Expected revision"):
		store.edit(command("stale", 1, [replace("/title", "Old")]))
	assert [item.command_id for item in store.edit_history("film", limit=1)] == ["a"]
	assert [item.command_id for item in store.edit_history("film", after_revision=2)] == ["b"]
	assert store.edit_history("film", after_revision=3) == ()
	assert store.history("film") == (1, 2, 3)


@pytest.mark.parametrize(
	"patch",
	[
		[replace("/title", "Changed"), replace("/edit_timeline/clips/0/source", "missing")],
		[replace("/title", "Changed"), {"op": "test", "path": "/title", "value": "wrong"}],
		[replace("/id", "another")],
		[{"op": "remove", "path": "/absent"}],
		[replace("/edit_timeline/clips/0/duration", 20)],
		[replace("/edit_timeline/clips/0/track_id", "absent")],
		[replace("/title", "Film")],
	],
)
def test_invalid_batch_has_no_partial_project_or_journal(store, patch):
	with pytest.raises((ValueError, StateConflictError)):
		store.edit(command("failed", 1, patch))
	assert store.read("film").project == project()
	assert store.history("film") == (1,) and store.edit_history("film") == ()
	assert store.edit(command("failed", 1, [replace("/title", "Fixed")])).revision == 2


def test_persistence_failure_rolls_back_project_and_receipt(store, tmp_path):
	with closing(sqlite3.connect(tmp_path / "project.db")) as db, db:
		db.execute(
			"CREATE TRIGGER fail_journal BEFORE INSERT ON video_edit_commands "
			"BEGIN SELECT RAISE(ABORT, 'journal unavailable'); END"
		)
	with pytest.raises(sqlite3.IntegrityError, match="journal unavailable"):
		store.edit(command("a", 1, [replace("/title", "A")]))
	assert store.read("film").number == 1 and store.edit_history("film") == ()
	with closing(sqlite3.connect(tmp_path / "project.db")) as db, db:
		db.execute("DROP TRIGGER fail_journal")
	assert store.edit(command("a", 1, [replace("/title", "A")])).revision == 2


def test_new_edits_clear_redo_and_external_save_forms_history_barrier(store):
	store.edit(command("a", 1, [replace("/title", "A")]))
	store.edit(command("u", 2, action="undo", target="a"))
	store.edit(command("b", 3, [replace("/title", "B")]))
	with pytest.raises(StateConflictError):
		store.edit(command("r", 4, action="redo", target="a"))
	store.save(project(), 4)
	assert store.edit_state("film").undo_command_id is None
	with pytest.raises(StateConflictError):
		store.edit(command("u-b", 5, action="undo", target="b"))
	store.edit(command("c", 5, [replace("/title", "C")]))
	store.edit(command("u-c", 6, action="undo", target="c"))
	assert store.edit_state("film").undo_command_id is None
	assert store.read("film").project == project()


def test_locked_track_requires_explicit_unlock(store):
	store.edit(command("lock", 1, [replace("/edit_timeline/tracks/0/locked", True)]))
	with pytest.raises(StateConflictError, match="Unlock"):
		store.edit(command("move", 2, [replace("/edit_timeline/clips/0/track_id", "V2")]))
	with pytest.raises(StateConflictError, match="Unlock"):
		store.edit(command("delete", 2, [replace("/edit_timeline", None)]))
	store.edit(
		command(
			"unlock-move",
			2,
			[
				replace("/edit_timeline/tracks/0/locked", False),
				replace("/edit_timeline/clips/0/track_id", "V2"),
			],
		)
	)
	assert store.read("film").project.edit_timeline.clips[0].track_id == "V2"


def test_undo_redo_restores_lock_created_by_same_batch(store):
	patch = [
		{"op": "add", "path": "/edit_timeline/tracks/-", "value": {"id": "V3", "kind": "video", "locked": True}},
		{
			"op": "add",
			"path": "/edit_timeline/clips/-",
			"value": {"id": "C2", "track_id": "V3", "kind": "video", "source": "source", "start": 0, "duration": 0.5},
		},
	]
	store.edit(command("add-locked", 1, patch))
	store.edit(command("undo-locked", 2, action="undo", target="add-locked"))
	assert store.read("film").project == project()
	store.edit(command("redo-locked", 3, action="redo", target="add-locked"))
	assert store.read("film").project.edit_timeline.tracks[-1].locked
	with pytest.raises(StateConflictError, match="Unlock"):
		store.edit(command("edit-locked", 4, [replace("/edit_timeline/clips/1/volume", 0)]))


def test_all_rfc_operations_and_schema_roundtrip(store):
	patch = [
		{"op": "copy", "from": "/title", "path": "/script"},
		{"op": "move", "from": "/script", "path": "/style"},
		{"op": "add", "path": "/script", "value": "Narration", "ignored_rfc_member": True},
		{"op": "remove", "path": "/edit_timeline/clips/0"},
		{"op": "add", "path": "/edit_timeline/clips/-", "value": project().edit_timeline.clips[0].model_dump()},
		{"op": "test", "path": "/style", "value": "Film"},
		replace("/title", "Edited"),
	]
	request = command("all", 1, patch)
	serialized = request.model_dump(mode="json", by_alias=True)
	assert serialized["patch"][0]["from"] == "/title"
	spec = editing_protocol()
	for schema in spec["schemas"].values():
		Draft202012Validator.check_schema(schema)
	Draft202012Validator(spec["schemas"]["command"]).validate(serialized)
	receipt = store.edit(EditCommand.model_validate_json(json.dumps(serialized)))
	Draft202012Validator(spec["schemas"]["receipt"]).validate(receipt.model_dump(mode="json"))
	assert store.read("film").project.script == "Narration"
	assert store.read("film").project.style == "Film"


@pytest.mark.parametrize(
	"change",
	[
		{"expected_revision": True},
		{"expected_revision": "1"},
		{"protocol": "unknown"},
		{"patch": [{"op": "replace", "path": "title", "value": "X"}]},
		{"patch": [{"op": "replace", "path": "/~2", "value": "X"}]},
		{"patch": [{"op": "replace", "path": "/title"}]},
		{"patch": [{"op": "replace", "path": "/edit_timeline/duration", "value": float("nan")}]},
		{"action": "undo"},
		{"target_command_id": "a"},
	],
)
def test_invalid_envelopes_rejected(change):
	payload = command("a", 1, [replace("/title", "A")]).model_dump(mode="json", by_alias=True)
	with pytest.raises(ValidationError):
		EditCommand.model_validate(payload | change)


def test_missing_project_and_two_client_conflict(store, tmp_path):
	with pytest.raises(NotFoundError):
		store.edit_state("missing")
	with pytest.raises(ValueError):
		store.edit_history("film", limit=True)
	other = SQLiteProjectStore(tmp_path / "project.db")
	try:
		assert other.edit_state("film").current.number == 1
		store.edit(command("first", 1, [replace("/title", "First")]))
		with pytest.raises(StateConflictError):
			other.edit(command("second", 1, [replace("/title", "Second")]))
		assert other.edit_state("film").current.project.title == "First"
	finally:
		other.close()
