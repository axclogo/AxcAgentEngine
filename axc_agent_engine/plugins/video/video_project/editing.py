"""Atomic project commands and shared linear undo history. 原子项目命令与共享线性撤销历史。"""

import json

import jsonpatch
from jsonpointer import JsonPointerException

from axc_agent_engine.extensions.errors import StateConflictError

from .contracts import EditCommand, EditReceipt, EditState, Project


def _stacks(store, current):
	undo: list[str] = []
	redo: list[str] = []
	previous = 0
	rows = store._db.execute(
		"SELECT receipt FROM video_edit_commands WHERE project_id=? ORDER BY revision", (current.project.id,)
	)
	for row in rows:
		receipt = EditReceipt.model_validate_json(row[0])
		if receipt.base_revision != previous:
			undo, redo = [], []
		if receipt.action == "apply":
			undo.append(receipt.command_id)
			redo.clear()
		elif receipt.action == "undo":
			redo.append(undo.pop())
		else:
			undo.append(redo.pop())
		previous = receipt.revision
	return (undo, redo) if previous == current.number else ([], [])


def read_state(store, project_id):
	with store._db:
		store._db.execute("BEGIN")
		current = store.read(project_id)
		undo, redo = _stacks(store, current)
		return EditState(
			current=current, undo_command_id=undo[-1] if undo else None, redo_command_id=redo[-1] if redo else None
		)


def _request_patch(store, command, current):
	if command.action == "apply":
		return [operation.model_dump(mode="json", by_alias=True) for operation in command.patch]
	undo, redo = _stacks(store, current)
	stack = undo if command.action == "undo" else redo
	if not stack or stack[-1] != command.target_command_id:
		raise StateConflictError("Undo/redo target is not the current shared history head; refresh edit_state")
	row = store._db.execute(
		"SELECT receipt FROM video_edit_commands WHERE project_id=? AND command_id=?",
		(command.project_id, command.target_command_id),
	).fetchone()
	target = EditReceipt.model_validate_json(row[0])
	return list(target.inverse if command.action == "undo" else target.patch)


def _check_locks(before, after):
	if before.edit_timeline is None:
		return
	tracks = {track.id: track for track in after.edit_timeline.tracks} if after.edit_timeline else {}
	clips = {clip.id: clip for clip in after.edit_timeline.clips} if after.edit_timeline else {}
	locked = {track.id for track in before.edit_timeline.tracks if track.locked}
	if not locked <= tracks.keys():
		raise StateConflictError("Unlock tracks before removing them")
	locked = {identifier for identifier in locked if tracks[identifier].locked}
	old = {clip.id: clip for clip in before.edit_timeline.clips}
	for identifier in old.keys() | clips.keys():
		left, right = old.get(identifier), clips.get(identifier)
		if left != right and any(clip is not None and clip.track_id in locked for clip in (left, right)):
			raise StateConflictError("Unlock tracks before editing their clips")


def _patched(project, patch):
	try:
		result = jsonpatch.apply_patch(project.model_dump(mode="json"), patch)
	except jsonpatch.JsonPatchTestFailed as exc:
		raise StateConflictError(f"JSON Patch test failed: {exc}") from exc
	except (jsonpatch.JsonPatchException, JsonPointerException) as exc:
		raise ValueError(f"Invalid JSON Patch: {exc}") from exc
	updated = Project.model_validate(result)
	if updated.id != project.id:
		raise ValueError("Editing cannot change the project ID")
	if updated == project:
		raise ValueError("An editing command must change the project")
	return updated


def _commit(store, command, current):
	updated = _patched(current.project, _request_patch(store, command, current))
	if command.action == "apply":
		_check_locks(current.project, updated)
	revision = store._save(updated, command.expected_revision)
	before, after = current.project.model_dump(mode="json"), updated.model_dump(mode="json")
	return EditReceipt(
		command_id=command.command_id,
		project_id=command.project_id,
		actor=command.actor,
		action=command.action,
		target_command_id=command.target_command_id,
		base_revision=current.number,
		revision=revision.number,
		patch=tuple(jsonpatch.make_patch(before, after).patch),
		inverse=tuple(jsonpatch.make_patch(after, before).patch),
	)


def apply_command(store, command):
	command = EditCommand.model_validate(command.model_dump(mode="json", by_alias=True))
	request = json.dumps(command.model_dump(mode="json", by_alias=True), sort_keys=True, allow_nan=False)
	with store._db:
		store._db.execute("BEGIN IMMEDIATE")
		row = store._db.execute(
			"SELECT request, receipt FROM video_edit_commands WHERE project_id=? AND command_id=?",
			(command.project_id, command.command_id),
		).fetchone()
		if row is not None:
			if row[0] != request:
				raise StateConflictError("command_id already belongs to a different request")
			return EditReceipt.model_validate_json(row[1])
		current = store.read(command.project_id)
		if current.number != command.expected_revision:
			raise StateConflictError(f"Expected revision {command.expected_revision}, found {current.number}")
		receipt = _commit(store, command, current)
		store._db.execute(
			"INSERT INTO video_edit_commands VALUES (?, ?, ?, ?, ?)",
			(command.project_id, command.command_id, receipt.revision, request, receipt.model_dump_json()),
		)
		return receipt
