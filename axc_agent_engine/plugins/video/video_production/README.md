# Durable video production

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry only adds Agent tools and requires that service. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Pins one project revision and explicitly authorized generation jobs. advance() performs bounded progress through generation, render and review, returning while remote jobs remain running. An explicit timeline uses selected assets; otherwise storyboard order defines the sequence. ready means a reviewed media candidate, never task acceptance. ReAct/POR and task_runtime remain the execution, retry and acceptance authorities.

Host mounts production_plugin(SQLiteProductionStore(Path(...))) and owns the database. Required services are borrowed from the runtime scope. Hosts choose polling cadence and retain a single writer per production database. There is no background polling, worker pool or new reasoning loop. Original artifacts are retained on cancellation. New revisions/selected candidates require a new production and output path.

Requires video.projects.v1, media.generation.v1, media.processing.v1 and media.review.v1; publishes video.production.v1. A lost render receipt leaves rendering: host-only reconcile_render(id, verified_media) or retry_render(id) resolves it. No automatic overwrite or invented success. Generation uncertainty uses the same job ID and read-only provider reconciliation. Review rejection is terminal; repair creates a new version. Fatal exceptions propagate with durable progress retained.

Explicit host exports from `host.py`: `PRODUCTION`, `PRODUCTION_RULE_SCHEMA`, `ProductionPort`, `ProductionRecord`, `ProductionSpec`, `SQLiteProductionStore`, `VideoProductionPlugin`, `production_plugin`, `production_verifier`

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `video_production_read` / `video_production_write` capabilities actually needed (review exposes only `_read`). Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

For independent task acceptance, the host registers `production_verifier(production, processing)` with the existing `VerifierRegistry` and `PRODUCTION_RULE_SCHEMA`. Resolve both services from a host-owned child scope, keep it alive during verification, and close it before host shutdown. The task candidate must be exactly `{ "production_id": "...", "sha256": "..." }`; the rule pins the production ID and `require_semantic`. The verifier re-probes actual bytes and persists evidence through the task verification record. This does not archive the MP4 into the task artifact store; the host retains or publishes that file explicitly. See [task acceptance tests](../../../../tests/video_workstation/test_task_acceptance.py).

Confirmed failed/cancelled generation makes the production `failed` and raises; other runtime failures retain the interrupted stage for explicit repair. Agent `advance` does not expose host-only render reconciliation/retry. Live provider and semantic-model acceptance still require actual host resources.

Each progress call owns one awaited request task and runs serially. Cancellation first stops and joins the current request, then reconciles remote cancellation. Scope before_close stops admission and active requests without closing host-owned databases, providers or the media processor.

## EO integration and domain boundaries

EO already belongs to task_runtime: `submit_task_result` submits a candidate, while independent verification and the host attempt budget control acceptance/retry. This plugin neither creates a new loop nor edits protected `evaluation_feedback`. POR plans complex work and ReAct executes tools under the existing runtime.

The production verifier includes the full review for rejected candidates as well as accepted ones: failed checks, expected/actual findings, locations, evidence references, pinned project revision and declared timeline-to-source/shot mapping. Exceptions from processing or reviewers propagate instead of becoming quality findings. Missing evidence must be retrieved before revising; references alone are not proof of evidence contents.

A rejected production stays terminal. Repair uses a new project revision, production ID and output path, reusing valid inputs and existing job IDs. When a contract pins `production_id`, submitting a different production cannot pass; the host must authorize a successor contract through the existing task APIs. Do not weaken acceptance rules or relabel old attempt artifacts as a fresh delivery. Report accepted delivery only after the task status is `accepted`.

This is reusable video-domain orchestration, not the universal media API: simple cutting, cropping or audio extraction only needs media_processing, optionally media_review. See [EO integration tests](../../../../tests/video_workstation/test_eo.py). Controlled models verify feedback consumption/target boundaries, not live semantic correction quality.

Before submitting generation, `advance` verifies selected local asset hashes. Before entering `rendering`, it persists `input_hashes` for every selected render input, including generated output, music and subtitles. `retry_render` rechecks those hashes after restart; changed inputs require a new production rather than silently changing the old one. Host-owned input files must remain immutable during an operation. `reconcile_render` verifies the existing output receipt without rebuilding it. See [input recovery tests](../../../../tests/video_workstation/test_production_inputs.py).

Project clip/shot audio volume is forwarded to rendering, and `ProductionSpec.music_volume` independently controls background music (default 0.2, range 0–2). Verification evidence includes pinned input hashes and effective frame-aligned output intervals alongside original source clip specifications. Quality rules retain the originally requested duration and tolerance; frame alignment never relaxes the acceptance contract.

## Workstation composition

There are ten explicitly optional plugin directories. Generation includes job and batch tools; transform, editing and creative behaviors use separate `behavior` manifests, satisfying the existing registry without changing core registration.

| Plugin | Current responsibility |
| --- | --- |
| media_assets | Local library, search/tags, quota and explicit historical retention |
| media_generation | Job/batch services and Agent tools, exact quotes, shared budget and original-job recovery |
| media_processing | Image/audio/video processing, multitrack, captions, interchange and transforms service |
| media_transforms | Image, preview, contact-sheet, caption-file and archive tools |
| media_review | Technical checks, injected semantic reviewer, locations and evidence |
| media_workflow | Reusable recipes, input/output references, persistence, cancellation and recovery |
| video_project | Storyboards, scene/character references, revisions, annotations and edit documents |
| video_editing | Editor-neutral commands, project revisions and shared undo/redo tools |
| video_creative | Prompt/storyboard/asset-description/translation drafts through the selected engine model |
| video_production | Version-pinned production, independent review and existing task verification |

See [public-host composition](../../../../tests/video_workstation/suite.py) for composition/closure and [complete behavior registration](../../../../tests/video_workstation/test_batches_creative.py). The fixture provider is for offline validation only; production requires actual host services. Hosts without media workflows do not need to enable these plugins.

`edit_timeline` resolves asset IDs to version-pinned paths. Generated shots validate prompts, references and first/last-frame roles; selected references are hashed before a paid submission. Review briefs include the pinned script, style, storyboard and edit requirements rather than only script text. `ProductionSpec.subtitle_mode/caption_style` selects soft or burned captions; the edit document owns locations, audio and text styles.

The [pinned BeefTV reference](https://github.com/glanderness/BeefTV/tree/5b748ef074b122ef331e1efc851b4bafa117e59d) was examined through features, storyboard-operations, timeline-to-ffmpeg, timeline-canonical-plan, timeline-fcpxml and render_hang_regression_test. Local media, storyboards, timelines, reusable recipes, libraries and portable archives have corresponding implementations. Domain records handle durable advancement; existing EO/POR/ReAct handle reasoning and independent acceptance.

Actual image/video generation, ASR/TTS, upscale, erasure, anonymization, depth and multiview require provider adapters. Request contracts and durable workflows are not implementations of those algorithms. Real semantic review also requires a host service. Reuse existing model selection and public provider contracts. UI, accounts, cloud/Eagle connections and interactive 3D views belong to the host; these plugins do not constitute the entire reference application. See media_processing for FCPXML interchange limits; canonical archive JSON retains complete render data.

## Host integration requirements

A real provider adapter must implement the selected operations, preserve the original idempotency key across restart, and report actual cancellation and cumulative costs. Download outputs completely into the host workspace before reporting local completion; remote URLs are not local files. Unknown receipts must not trigger another paid submission. Selected reference roles and model capabilities must reach the provider API. Credentials, external clients and output publication remain host-owned.

A semantic reviewer must actually read the supplied evidence and use a capable model or service. The text auxiliary-model interface does not encode images or audio. Live provider quality, semantic review and native editor import require separate acceptance with real resources; deterministic fixtures establish orchestration only.
