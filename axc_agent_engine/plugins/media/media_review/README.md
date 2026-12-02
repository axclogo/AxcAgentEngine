# Hash-bound media review

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry only adds Agent tools and requires that service. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Checks only the configured video/audio streams, dimensions and duration, with an explicit duration tolerance. Dimensions and duration are optional; width and height must be specified together. At least one check is required. Existing defaults still require video and audio streams. Returns facts, rules, findings and the exact file hash. Semantic review is opt-in and requires a host SemanticReviewer plus a nonempty brief. Technical success does not claim narrative, visual or audio quality.

Mount review_plugin(reviewer=None) after a media.processing.v1 provider. The plugin creates its lightweight service and borrows processing through its scope. An injected reviewer remains host-owned. No model keys, prompts hidden in task acceptance, or provider clients are created.

Requires media.processing.v1, publishes media.review.v1. contracts.py explicitly exports ReviewPort, SemanticReviewer and DTO contracts. Missing semantic resources fail; reviewer exceptions propagate. Final task acceptance still belongs to task_runtime and its verifier.

Explicit host exports from `host.py`: `REVIEW`, `Finding`, `FindingLocation`, `MediaReviewPlugin`, `ReviewPort`, `ReviewReport`, `ReviewRules`, `SemanticReviewer`, `review_plugin`

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `media_review_read` / `media_review_write` capabilities actually needed (review exposes only `_read`). Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

## Independent media use

No project, generation, production or EO service is required. Mount `processing_plugin(processor)` and `review_plugin(...)` only; a host may also register the behavior tools when needed.

- Audio: `ReviewRules(require_video=False, duration=2.0)`.
- Still image: `ReviewRules(require_audio=False, width=640, height=360)`.
- Full video: `ReviewRules(duration=5.0, width=1280, height=720)`.

`Finding` carries expected/actual values, optional `FindingLocation` (media-relative seconds, component, asset hint, track/frame indices), and evidence references. A finding may be global; absence of a location is not permission to invent one. Evidence references are opaque host references, not automatically fetched bytes or task artifacts. The host supplies retrieval tools or explicitly publishes evidence into the task artifact store when EO needs those bytes. Shot/storyboard mapping belongs to the production layer, never this media service.

See [standalone media verification](../../../../tests/video_workstation/test_reusable_media.py).

`FindingLocation.region` locates a problem within a frame. Contact-sheet and audio/frame extraction tools from media_processing can produce evidence before retrying; the semantic reviewer must actually inspect supplied evidence. The existing text auxiliary-model interface does not itself encode image/audio inputs. Any common multimodal adapter change is subject to the [separate integration evaluation](../../video/video_production/INTEGRATION_REVIEW.txt).
