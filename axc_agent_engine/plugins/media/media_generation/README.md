# Generation jobs and budgets

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry only adds Agent tools and requires that service. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Handles image/video/audio/transcription provider jobs through an injected GenerationProvider. Host-only authorize(request) obtains an upper-bound quote and reserves budget. Agent tools can only submit, inspect, refresh or cancel an existing authorized job. Costs are integer micro-units in one host-selected currency, never floating-point money.

The host owns SQLiteJobStore, provider clients and GenerationService(store, providers, budget=..., currency=...). Mount generation_plugin(service). Provider submit MUST use the supplied idempotency key; lookup must recover by that same key. Outputs are provider references; production requires materialized workspace files. No provider SDK, key management, network client or automatic download is bundled.

No service dependencies. Publishes media.generation.v1. GenerationPort, GenerationProvider and DTOs are public in contracts.py. Failed/cancelled/timeout submissions retain their reservation and submitting/cancel_pending state until a receipt settles them. Never auto-resubmit; lookup returning None is not proof of absence. Provider overcharges are persisted and then raised.

Explicit host exports from `host.py`: `GENERATION`, `GenerationJob`, `GenerationObservation`, `GenerationPort`, `GenerationProvider`, `GenerationRequest`, `GenerationResult`, `GenerationService`, `MediaGenerationPlugin`, `Quote`, `SQLiteJobStore`, `generation_plugin`

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `media_generation_read` / `media_generation_write` capabilities actually needed (review exposes only `_read`). Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

The provider receives the pinned `Quote` in `submit(request, idempotency_key, quote)` and must enforce its currency, expiry and maximum charge. Terminal receipts carry the final cumulative charge. `inspect(job_id)` queries provider evidence without changing the ledger, for task reconciliation; `refresh(job_id)` persists the receipt. A missing receipt remains unknown. Host authorization methods are intentionally absent from Agent tools.

## Exact proposals, batches and capability validation

`propose(request)` returns a `GenerationProposal` without authorizing or submitting it. Host-only `authorize_batch(proposals)` atomically reserves all exact quoted requests or none; it returns a durable `GenerationBatch`. `read_batch`, `advance_batch`, `cancel_batch` retain original job IDs across restarts and run serially. Mount `generation_batches_plugin(service)` for `GENERATION_BATCHES` / `GenerationBatchPort`; [GenerationBatchesPlugin](../media_generation_batches/README.md) exposes tools without authorization. An uncertain job stops batch advance with its error; no other paid work is silently continued.

`CatalogProvider(provider, models)` validates explicit host-selected `ModelCapability` entries: model, kind/operation, JSON Schema parameters, reference limit and required role indexes. It is a validation wrapper, not a supplier selector, credential store or discovered model registry. `reference_roles` expresses first/last frames, masks, character/scene references using indexes into immutable request references. Model-specific capability facts must come from the chosen provider, not assumptions.

Kinds cover text/image/video/audio/transcript/depth/mesh. Operations include generation, image editing, upscale, subtitle/watermark erasure, anonymization, transcription, translation, speech, depth and multiview. These are requests executed by a host-injected provider, not bundled AI models. Real support requires an adapter implementing the operation, output download, cancellation and cost receipts. The catalog rejects unsupported combinations before charging. Transcript JSON used by downstream caption transforms must follow that plugin's documented segment schema. Existing text model selection remains the host's responsibility.

Additional explicit host names are `GENERATION_BATCHES`, `GenerationBatch`, `GenerationBatchPort`, `GenerationProposal`, `CatalogProvider`, `ModelCapability`, `generation_batches_plugin`. See [batch and model-routing tests](../../../../tests/video_workstation/test_batches_creative.py).
