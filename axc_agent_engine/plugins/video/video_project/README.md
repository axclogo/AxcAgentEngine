# Versioned video projects

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry only adds Agent tools and requires that service. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Stores scripts, character references, scenes, shots, immutable asset references and ordered timelines. Saves use expected_revision (zero creates); restoration appends a new revision and retains history. Duplicate IDs and broken references fail before writes.

The host constructs SQLiteProjectStore(Path(...)) and mounts project_plugin(store). The host closes the store after host.close(). Asset paths reference host-managed files; saving a document does not copy, download or delete assets.

No service dependencies. Publishes video.projects.v1. ProjectPort and its DTOs in contracts.py are public cross-plugin contracts.

Explicit host exports from `host.py`: `PROJECTS`, `Asset`, `Character`, `Clip`, `Project`, `ProjectPort`, `Revision`, `SQLiteProjectStore`, `Scene`, `Shot`, `VideoProjectPlugin`, `project_plugin`

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `video_project_read` / `video_project_write` capabilities actually needed (review exposes only `_read`). Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

Timeline `Clip.crop` accepts the media-processing `CropRegion` data contract; it does not require a processing service merely to store a project. Reuse unchanged assets and authorized generation jobs when editing a revision; save affected clip changes as a new revision. Production pins that revision and never rewrites the prior one.

`Clip.audio_volume` and `Shot.audio_volume` retain source-audio selection with the project revision: default 1, range 0–2, 0 means mute. Durations describe requested source intervals; the selected processor aligns cumulative output cuts to its configured frame rate. `timeline` is the ordered form; `edit_timeline` is the mutually exclusive multitrack form.

## Storyboards and multitrack revisions

`edit_timeline: Timeline` saves the reusable media edit document; media sources are project asset IDs, resolved to paths only during production. `Shot` also retains image prompt, narration/dialogue, framing, camera/movement, references and first/last-frame asset IDs. Scene/character references must resolve to assets; first/last frames require images. Project style and `Annotation` records retain text, media location, time/region and resolution state; asset provenance includes license and generation job ID. `Annotation` is also exported from host.py.

`video_storyboard_edit` atomically appends, updates or removes rows with `expected_revision`; IDs and references are checked by the same project contract. It never deletes underlying files. Historical media must be pinned by the host with [media_assets](../../media/media_assets/README.md) before allowing library purges. Storage alone neither copies nor pins external files. Draft creation and prompt optimization use the separate [video_creative](../video_creative/README.md) behavior, reusing the selected engine model.
