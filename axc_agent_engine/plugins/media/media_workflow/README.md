# Reusable media recipes

Host composition: `workflows_plugin(SQLiteRecipeStore(Path(...)))`, with explicit providers for media.generation.v1, media.processing.v1 and media.transforms.v1. Publishes media.workflows.v1. The host closes the database after host shutdown. MediaWorkflowPlugin adds opt-in tools; YAML only accepts enabled and media_workflow_read/write capabilities must be granted explicitly.

Save immutable recipe revisions with optimistic concurrency. Inputs use `{"$input": "slot"}`; preceding outputs use `{"$step": "step-id", "output": 0}`. All references and cycles are validated. Supported steps: generate, render, thumbnail, extract_audio, image, preview, contact_sheet, captions. Arguments match the existing media DTOs; no executable code or resource objects live in recipes. start pins a saved revision and exact inputs. advance performs one bounded step, retaining completed outputs and hashes across restart.

Generation pauses at awaiting_authorization. The host reads pending_request, obtains and approves a quote through its existing GenerationService, then bind_job pins the exact matching authorized job. Agent tools cannot grant authorization or replace job IDs. Unknown submissions query their original jobs. Input hashes stay pinned while a generation job is pending, including between progress calls and across restart. Local writes left running after interruption require host reconcile(actual output paths) or retry with unchanged input hashes, including per-caption font files; existing outputs are never overwritten. Completed outputs cannot change silently. Cancel retains artifacts, stops active work and settles known jobs. Configuration, resources and verifier errors propagate, never become quality feedback.

succeeded means the recipe executed, not task acceptance. Use existing POR/ReAct/EO and independent media/production review for acceptance; this plugin is a deterministic media pipeline, not another reasoning loop or scheduler. Runtime shutdown joins its owned request and releases borrowed services; injected stores, providers and processor remain host-owned. Each database has one writing host.

Public exports: WORKFLOWS, MediaRecipe, MediaWorkflowPort, RecipeRevision, RecipeRun, RecipeStep, StepReceipt, MediaWorkflowPlugin, SQLiteRecipeStore, workflows_plugin.

The host entry is `save_recipe(recipe, expected_revision)` / `read_recipe(id, revision)`. Recipe and revision DTOs serialize to JSON for import/export and reusable templates; use fresh output bindings for each run. `captions` uses `CaptionFileRequest`, allowing a normalized transcription output to become SRT/VTT/JSON. See [restart/cancel acceptance](../../../../tests/video_workstation/test_recipes.py) and [caption-file acceptance](../../../../tests/video_workstation/test_export_and_regressions.py). No model inference is performed by the recipe scheduler.

Registration metadata and interface dependencies are owned by [manifest.json](manifest.json).
