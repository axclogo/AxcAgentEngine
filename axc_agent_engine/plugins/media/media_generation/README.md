# Generation jobs and budgets

Registration identity and dependencies: [manifest.json](manifest.json). Runtime entry publishes the service; behavior entry adds both single-job and batch Agent tools and requires both declared services. Neither is auto-registered. YAML only accepts `enabled`; credentials, budgets, executables and databases enter through host objects, not YAML.

Handles image/video/audio/transcription provider jobs through an injected GenerationProvider. Host-only authorize(request) obtains an upper-bound quote and reserves budget. Agent tools can propose exact quotes and read, submit, inspect, refresh or cancel host-authorized jobs/batches; they cannot authorize spending. Costs are integer micro-units in one host-selected currency, never floating-point money.

The host owns SQLiteJobStore, provider clients and GenerationService(store, providers, budget=..., currency=...). For Agent tools mount both `generation_plugin(service)` and `generation_batches_plugin(service)` over that same service instance. Provider submit MUST use the supplied idempotency key; lookup must recover by that same key. Outputs are provider references; production requires materialized workspace files. No provider SDK, key management, network client or automatic download is bundled.

Runtime entries have no service dependencies and independently publish `media.generation.v1` and `media.generation.batches.v1`. The Agent behavior requires both; missing either fails during activation, with no partial tool registration. GenerationPort, GenerationProvider and DTOs are public in contracts.py. Failed/cancelled/timeout submissions retain their reservation and submitting/cancel_pending state until a receipt settles them. Never auto-resubmit; lookup returning None is not proof of absence. Provider overcharges are persisted and then raised.

Explicit host exports from `host.py`: `GENERATION`, `GenerationJob`, `GenerationObservation`, `GenerationPort`, `GenerationProvider`, `GenerationRequest`, `GenerationResult`, `GenerationService`, `MediaGenerationPlugin`, `Quote`, `SQLiteJobStore`, `generation_plugin`

Executable composition and local verification: [workstation acceptance](../../../../tests/video_workstation/test_host.py). Run `.venv/bin/python -m pytest tests/video_workstation -q` serially. These tests use deterministic providers and tiny single-thread media fixtures; they do not validate a live generation provider.

Agent tools also require explicit `runtime.allowed_capabilities`: grant only the `media_generation_read` / `media_generation_write` capabilities actually needed. Registration/enabling never grants capabilities. Runtime factories do not own injected resources. Use separate workspaces and databases for separate applications.

The provider receives the pinned `Quote` in `submit(request, idempotency_key, quote)` and must enforce its currency, expiry and maximum charge. Terminal receipts carry the final cumulative charge. `inspect(job_id)` queries provider evidence without changing the ledger, for task reconciliation; `refresh(job_id)` persists the receipt. A missing receipt remains unknown. Host authorization methods are intentionally absent from Agent tools.

## Exact proposals, batches and capability validation

`propose(request)` returns a `GenerationProposal` without authorizing or submitting it. Host-only `authorize_batch(proposals)` atomically reserves all exact quoted requests or none; it returns a durable `GenerationBatch`. `read_batch`, `advance_batch`, `cancel_batch` retain original job IDs across restarts and run serially. Mount `generation_batches_plugin(service)` for `GENERATION_BATCHES` / `GenerationBatchPort`; `MediaGenerationPlugin` exposes these batch tools alongside job tools, without authorization. An uncertain job stops batch advance with its error; no other paid work is silently continued.

`CatalogProvider(provider, models)` validates explicit host-selected `ModelCapability` entries: model, kind/operation, JSON Schema parameters, reference limit and required role indexes. It is a validation wrapper, not a supplier selector, credential store or discovered model registry. `reference_roles` expresses first/last frames, masks, character/scene references using indexes into immutable request references. Model-specific capability facts must come from the chosen provider, not assumptions.

Kinds cover text/image/video/audio/transcript/depth/mesh. Operations include generation, image editing, upscale, subtitle/watermark erasure, anonymization, transcription, translation, speech, depth and multiview. These are requests executed by a host-injected provider, not bundled AI models. Real support requires an adapter implementing the operation, output download, cancellation and cost receipts. The catalog rejects unsupported combinations before charging. Transcript JSON used by downstream caption transforms must follow that plugin's documented segment schema. Existing text model selection remains the host's responsibility.

Additional explicit host names are `GENERATION_BATCHES`, `GenerationBatch`, `GenerationBatchPort`, `GenerationProposal`, `CatalogProvider`, `ModelCapability`, `generation_batches_plugin`. See [batch and model-routing tests](../../../../tests/video_workstation/test_batches_creative.py).

## Responsibility and composition boundaries

| Owner | Responsibility |
| --- | --- |
| `MediaGenerationPlugin` | One Agent registration/YAML switch; five job tools and four proposal/batch tools, with explicit capabilities |
| `GenerationPort` | Read/inspect/submit/refresh/cancel individual authorized jobs |
| `GenerationBatchPort` | Quote proposals and read/advance/cancel already authorized batches |
| `GenerationService` + `SQLiteJobStore` | Shared budget ledger, exact authorization, original job IDs and durable receipts; batch advance delegates to ordinary job operations |
| Host | Approve spending, inject providers/store/budget, own credentials, materialize output files and close resources |

Batching does not create another provider client, ledger, scheduler or reasoning loop. Generating a request does not edit a video project, render local media, review quality or accept a task. Those responsibilities remain in their respective plugins. A proposal is not an authorized job.

The tool adapter only validates requests, dispatches to the explicitly bound job/batch port and serializes receipts. Both tool groups share that adapter; authorization, budget settlement and job transitions remain in the service/store. Read capability does not permit either single-job submission or batch advance.

The two service contracts and runtime factories remain independently usable by host consumers. Their signatures and service IDs are unchanged. The existing runtime entry ID `media_generation_batches.runtime` belongs to this package's `batches_runtime` entry; it is not a separate plugin package or an alias for a removed behavior.

For an already constructed host-owned `service`, compose:

```python
from axc_agent_engine.plugins.media.media_generation.host import (
	MediaGenerationPlugin,
	generation_batches_plugin,
	generation_plugin,
)

runtime_plugins = (generation_plugin(service), generation_batches_plugin(service))
# Register MediaGenerationPlugin in the host registry. 在宿主注册表注册 MediaGenerationPlugin。
```

Enable only `plugins.media_generation: {enabled: true}` and grant `media_generation_read` / `media_generation_write` as required. Tools are `media_generation_read`, `media_generation_inspect`, `media_generation_submit`, `media_generation_refresh`, `media_generation_cancel`, `media_generation_propose`, `media_generation_batch_read`, `media_generation_batch_advance` and `media_generation_batch_cancel`. There are no authorization tools. Tool names, request payloads, job/batch IDs and persisted schemas remain unchanged.

The behavior acquires both services through its Agent scope and releases the borrows on close; runtime factories do not close the injected service, database or providers. Invalid input, missing services, persistence errors and provider failures propagate directly. An uncertain submission stops batch advance and retains the original job ID/reservation for explicit reconciliation.

[Public-host behavior acceptance](../../../../tests/video_workstation/test_generation_behavior.py) covers proposal without reservation, host authorization, all nine tools, persisted recovery, cancellation receipts, missing dependencies, rejected retired entries, read-only capability enforcement and resource ownership. Deterministic providers validate orchestration, not live-provider generation quality. Interface migration is documented in [MIGRATION](../../../../docs/MIGRATION.md#媒体生成行为合并版本号不变).

## Cancellation while awaiting a provider

Submission and refresh requests are tracked per job, outside a service-wide network lock. `cancel(job_id)` records cancellation intent, cancels and joins that job's local request, then calls the provider using the original idempotency key. Concurrent cancellation callers share one operation; cancelling a caller does not revoke an already requested stop. Another submit/refresh for that active job raises `StateConflictError`; unrelated jobs do not block its cancellation. Local request cleanup and SQLite intent-write errors are reported after remote cancellation is attempted. Host-owned provider clients and stores are not closed.

The provider must make its local async requests cancellable and implement `cancel(idempotency_key)` even when the submission response has been lost. A remote job ID is not required by this contract. If the provider cannot yet identify or confirm the operation, its error propagates and the job remains `cancel_pending` with the full reservation; a running receipt also remains `cancel_pending`. Neither means the remote computation has stopped. Later explicit `cancel` or `refresh` reconciles that same key, including after reopening the store; never resubmit. Only a terminal receipt settles actual costs. If intent persistence itself fails, the error is reported and the last successfully stored state remains authoritative; local stopping and the provider cancellation attempt still proceed.

An adapter that cannot interrupt local requests or stop remote execution does not satisfy full stop acceptance. This plugin does not invent remote termination, kill host-owned clients or hide unknown charges. Deterministic public-host cancellation tests in `tests/video_workstation/test_generation_cancellation.py` verify control, durable receipts, restart and failure behavior; they do not establish a live provider's termination capability.
