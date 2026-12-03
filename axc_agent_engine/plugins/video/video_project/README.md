# Versioned video projects

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry only adds Agent tools and requires that service. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Stores scripts, character references, scenes, shots, immutable asset references and ordered timelines. Saves use expected_revision (zero creates); restoration appends a new revision and retains history. Duplicate IDs and broken references fail before writes.

The host constructs SQLiteProjectStore(Path(...)) and mounts project_plugin(store). The host closes the store after host.close(). Asset paths reference host-managed files; saving a document does not copy, download or delete assets.

No service dependencies. The project runtime publishes `video.projects.v1`; the optional editing runtime publishes `video.project_editing.v1`. `ProjectPort`, `ProjectEditingPort`, their DTOs and `editing_protocol` in `contracts.py` are public cross-plugin contracts.

Explicit host exports are listed in [host.py](host.py); ordinary project interfaces remain unchanged. Editing adds `EDITING`, `EditCommand`, `EditReceipt`, `EditState`, `ProjectEditingPort`, `editing_protocol`, `project_editing_plugin` and three methods on `SQLiteProjectStore`.

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `video_project_read` / `video_project_write` capabilities actually needed (review exposes only `_read`). Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

Timeline `Clip.crop` accepts the media-processing `CropRegion` data contract; it does not require a processing service merely to store a project. Reuse unchanged assets and authorized generation jobs when editing a revision; save affected clip changes as a new revision. Production pins that revision and never rewrites the prior one.

`Clip.audio_volume` and `Shot.audio_volume` retain source-audio selection with the project revision: default 1, range 0–2, 0 means mute. Durations describe requested source intervals; the selected processor aligns cumulative output cuts to its configured frame rate. `timeline` is the ordered form; `edit_timeline` is the mutually exclusive multitrack form.

## Storyboards and multitrack revisions

`edit_timeline: Timeline` saves the reusable media edit document; media sources are project asset IDs, resolved to paths only during production. `Shot` also retains image prompt, narration/dialogue, framing, camera/movement, references and first/last-frame asset IDs. Scene/character references must resolve to assets; first/last frames require images. Project style and `Annotation` records retain text, media location, time/region and resolution state; asset provenance includes license and generation job ID. `Annotation` is also exported from host.py.

`video_storyboard_edit` atomically appends, updates or removes rows with `expected_revision`; IDs and references are checked by the same project contract. It never deletes underlying files. Historical media must be pinned by the host with [media_assets](../../media/media_assets/README.md) before allowing library purges. Storage alone neither copies nor pins external files. Draft creation and prompt optimization use the separate [video_creative](../video_creative/README.md) behavior, reusing the selected engine model.

## Editor-neutral editing protocol

`axc.video.edit/1` is a project command envelope. Its `patch` array follows [RFC 6902 JSON Patch](https://www.rfc-editor.org/rfc/rfc6902), including add/remove/replace/move/copy/test, with [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) paths. The whole envelope uses JSON; only a bare patch array uses `application/json-patch+json`. `editing_protocol()` returns fresh JSON Schemas for the project, command, receipt and state, plus supported operations and conventions. Serialize commands with `model_dump(mode="json", by_alias=True)` or `model_dump_json(by_alias=True)` to retain the standard `from` key. Unsupported envelope versions/fields fail; unknown operation members are ignored as required by RFC 6902.

[OpenTimelineIO](https://opentimelineio.readthedocs.io/en/latest/tutorials/otio-file-format-specification.html) describes editorial interchange, not this command/transaction protocol. There is no OTIO importer/exporter here. Existing [FCPXML/archive export](../../media/media_processing/README.md#interchange-and-resource-ownership) is separate. The canonical project retains storyboards, assets, annotations and the existing multitrack model; it is not labeled OTIO or a universal editor file format.

The host maps any editor, including Twick, to this document. Both UI and Agent submit commands to the same service and database. No editor JSON, frontend package, HTTP/WebSocket server, credentials, media download or model client is embedded in the plugin. `actor` records a descriptive origin, not authenticated identity; the host handles authorization and trusted actor attribution.

| Host API | Result and effects |
| --- | --- |
| `editing_protocol()` | Fresh JSON-compatible dictionary of schemas/conventions; no I/O |
| `project_editing_plugin(service)` | Explicit runtime plugin over an injected `ProjectEditingPort`; does not own or close it |
| `store.edit(EditCommand(...))` | `EditReceipt`; one atomic project revision and journal entry, or no write |
| `store.edit_state(project_id)` | `EditState`: consistent current `Revision`, next undo/redo original command IDs, or `None` |
| `store.edit_history(project_id, after_revision=0, limit=100)` | Ordered tuple of receipts with revision strictly greater than cursor; limit 1–1000; empty tuple ends a page |

### Commit, undo and recovery

- Create the initial project with `save(project, 0)`, then send all collaborative edits through `edit`. Each command carries a nonempty project/command ID and actor, a strict positive integer `expected_revision`, and `action`. Apply requires a nonempty patch and no target. Undo/redo requires `target_command_id` and no patch.
- A batch applies sequentially to an isolated document and validates the final project once. This permits adding an asset, a track and a referring clip in one command. Source references, IDs, ranges, field constraints and project identity must remain valid. No-op batches are rejected. Intermediate incomplete documents never become visible. Track locks block changed/added/moved/removed clips on tracks that remain locked; explicitly unlock first or in the same batch. A locked track cannot be removed in the same batch; commit its unlock first.
- Revision and receipt commit in the same SQLite transaction. A stale version or failed `test` raises `StateConflictError`; reread state and deliberately regenerate the command. Invalid patch/model/input raises `ValueError` (including Pydantic `ValidationError`), missing projects raise `NotFoundError`, persistence errors propagate. There is no implicit retry or merging.
- Command IDs are scoped to a project. Replaying the identical normalized command returns its original receipt without a write, even after later changes or restart. Reusing an ID for a different request raises `StateConflictError`. A replayed receipt does **not** describe the latest state: read `edit_state` to resynchronize.
- Each apply batch is one shared undo step. Undo/redo must target the eligible ID from `edit_state`; this is linear history, not selective undo or a CRDT. If a human edited after an Agent, undo the human step before undoing the Agent step. New apply clears redo. Undo and redo append revisions; they never erase history. Undo/redo targets remain the original apply ID. Replaying a validated history step restores its lock state too; a lock created by that same step does not prevent undo.
- Full `save`, storyboard edits and `restore` outside this protocol create a history barrier: earlier commands remain readable but cannot be undone across it. There is no silent overwrite of intervening changes. Their original project APIs retain their existing semantics.
- Receipts contain the actual normalized forward `patch`, its `inverse`, base/new revision, command, actor and action. Apply a receipt in the UI only when its base matches the local revision; otherwise reload state. Do not derive UI history solely from `edit_history`, since external project saves are not command receipts. The cursor is the last receipt's revision; read state to detect gaps.
- Edit commits are synchronous and have no cancellation point inside a transaction. Cancellation before execution writes nothing; cancellation after commit preserves the receipt. Following a lost response, resend the same command ID/payload, then synchronize. Undo reverses project references only: existing media, processing output, generated assets and charges are not deleted or refunded. The host pins historical assets and closes the store after consumers/host close.

### Timeline and editor mapping

Time values are seconds: `start` is position on the project timeline; `source_start` is the source offset; `duration` is playback duration, so video/audio consumes `duration * speed` source seconds. Production checks real file ranges and hashes. Visual tracks use `order` for layering. Clips refer to stable `track_id` and asset `source` IDs; file paths stay on asset records. Placement uses pixel coordinates, opacity is 0–1, volume is 0–2 and 0 mutes. The document does not encode UI selection, zoom, drag state or authenticated users. Output frame rate/resolution remain explicit production settings.

JSON Pointer addresses arrays by index, not ID. Resolve an index against the exact expected revision; a `test` on the entity ID is useful when constructing a patch. Insert/delete operations shift subsequent indices within the same batch. The host converts its editor's units and IDs and must reject unsupported editor features instead of dropping them. Empty projects use `edit_timeline: null`; a non-null timeline still requires a positive duration and at least one track/clip.

For “take source seconds 5–12, mute, place on V2 at second 20”, add a video clip with `source_start: 5`, `duration: 7`, `speed: 1`, `volume: 0`, `start: 20`, `track_id: "V2"` and the existing source asset ID. Add its track if needed and set timeline duration to at least 27 in the same batch. This changes the edit decision; a later processing/production call creates the rendered file.

### Host composition

Install `pip install 'axc-agent-engine[video-editing]'`. Only editing execution/state requires the optional JSON Patch dependency; importing ordinary project APIs and existing project save/read paths remains independent. This runnable example needs no media files:

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.video.video_project.host import (
	EDITING,
	EditCommand,
	Project,
	SQLiteProjectStore,
	project_editing_plugin,
	project_plugin,
)


async def main():
	with TemporaryDirectory() as directory:
		store = SQLiteProjectStore(Path(directory) / "project.db")
		host = create_host(runtime_plugins=(project_plugin(store), project_editing_plugin(store)))
		try:
			store.save(Project(id="film", title="Draft"), 0)
			editor = host.capabilities.require(EDITING)
			receipt = editor.edit(
				EditCommand(
					command_id="rename-1",
					project_id="film",
					expected_revision=1,
					actor="human",
					action="apply",
					patch=({"op": "replace", "path": "/title", "value": "My film"},),
				)
			)
			editor.edit(
				EditCommand(
					command_id="undo-1",
					project_id="film",
					expected_revision=receipt.revision,
					actor="human",
					action="undo",
					target_command_id="rename-1",
				)
			)
			assert editor.edit_state("film").current.project.title == "Draft"
		finally:
			await host.close()
			store.close()


asyncio.run(main())
```

For Agent access additionally register/enable [VideoEditingPlugin](../video_editing/README.md); UI callers use the same injected service through host-owned transport. For custom persistence implement all three `ProjectEditingPort` methods with the same atomicity and history semantics. `ProjectPort` and `video.projects.v1` remain unchanged; the new service does not require custom project providers to grow methods automatically. The SQLite backend adds its journal table to the existing database and preserves prior project revisions.

Verification: [protocol cases](../../../../tests/video_workstation/test_editing_protocol.py), [public Agent/host/render/restart/cancellation flow](../../../../tests/video_workstation/test_editing_host.py). Twick browser integration and live-model editing quality require host-side acceptance and are not established by these tests.
