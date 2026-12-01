# Changelog

All notable changes to AxcAgentEngine are documented in this file.

## 3.4.0 (unreleased)

### Responsibility-based interface refactoring (2026-12-01; not released)

- Eliminate all 21 overlong functions and 47 wide signatures. Add AST checks covering the whole
  source tree, with no size or signature exceptions and no catch-all compatibility adapters.
- Separate host resource binding, declarative Agent identity and execution context; keep concrete
  plugin implementation imports out of the engine. Migrate in-repository hosts, examples and tests.
- Introduce typed lifetime, observation, audit, tracing, memory, evaluation and simulation options.
  Remove redundant configuration-field builders and unused externalization parameters.
- Split model/tool/result phases, graph ingestion, skill result presentation, cost findings and tool
  definition factories. Preserve fresh schemas, bound callbacks and per-run snapshots.
- Own the underlying Agent iterator during HTTP streaming so consumer disconnect releases it.
  Preserve false-valued explicitly supplied Agent and simulation resources.
- Public signatures intentionally change; see PLUGIN_DEVELOPMENT for migration instructions.

### Architecture and regression hardening (2026-12-01; not released)

- Own ordinary run streams and host operations through shutdown; reject duplicate loaded Agent names,
  reject work after close, aggregate cleanup failures and retain failed resources for retry.
- Require an explicitly registered and enabled strategy. Remove runtime.routing and engine knowledge
  of builtin resource names; publish StrategyRuntime operations and declarative session exclusion.
- Validate POR observations strictly; preserve successful work through replanning, validate replacement
  plans atomically and propagate fatal model/hook failures without heuristic fallback.
- Attribute auxiliary typed model calls to run usage/telemetry, including child and terminal hooks;
  budget both tool schemas and messages, reserving schema space before context compression.
- Continue task-mode POR after child failure through authorized corrective tools while preserving
  independent acceptance, replacement evidence and unknown-write safeguards.
- Add readonly task transactions, indexed status pagination and event cursors. Rename generic
  tool-output ArtifactRef to ToolArtifactRef; task evidence retains tasks.ArtifactRef.
- Remove blanket mypy error-category exclusions and add Python 3.11–3.13 CI, coverage and wheel smoke checks.
- Preserve dependency execution errors and reconciliation cleanup failures on cancellation/timeouts across Python versions.


### Context and plugin cleanup (local acceptance; not released)

- Make message transformation uniformly asynchronous across plugins and all execution strategies.
  Remove recall's thread/nested-event-loop bridge; preserve host loop ownership and cancellation.
- Reject malformed message roles and unidentifiable tool results instead of rewriting or dropping them;
  retain valid empty tool results through compression and provider dispatch.
- Remove ignored ToolOutput truncation arguments, the unused durable_tools.max_chars option, redundant
  token forwarding, the pass-through artifact reader and the test-only command presenter wrapper.
  Artifact search consumes the declared ArtifactSearchMatch structure without alternate-field guessing.
- Use one strict JSON protocol for model memory extraction; remove pipe/Markdown/prose parsing and
  silent score coercion. Propagate memory, reflection and MCP cleanup errors instead of logging success.
  Failed MCP connections remain owned until explicit cleanup succeeds.
- Preserve explicitly injected policies, executors, input providers and stores even when false-valued;
  only None selects a documented default. Cover host-deny policies and persistent compaction storage.
- Update all callers, regression fixtures and plugin interface documentation. Version unchanged; not released.

### Remove implicit resource substitution

- Compression fails at initialization for missing/incomplete configured recall resources. Disabled recall
  performs no external reads or writes. An empty external result no longer triggers local-history recall.
- Remove permissive recall result coercion and the unused write-hook context argument; require documented
  result fields. Keep synchronous/asynchronous resource methods as explicit supported interfaces.
- Preserve explicitly injected command executors even when their boolean value is false, preventing a
  local executor from bypassing the host's execution and effect-containment boundary.

### Workspace effect settlement and durable cleanup (local acceptance; not released)

- Record builtin file effects from the actual resolved mutation target. Persist effect boundaries and the
  attempt's exported patch; verification rejection retries only known, workspace-contained effects with
  candidate-bound patch evidence, within max_attempts. External and unknown effects remain blocked.
- Add host-owned WorkspaceHandle.contains_effects (default false) and GitWorktreeProvider's matching option.
  Command containment is an explicit executor guarantee; cwd alone never grants it.
- Add TaskRuntime.release_workspace(task_id, attempt_id), restoring cleanup handles from durable records.
  Reject active attempts, unresolved effects, active reconciliation and repeated/concurrent release.
  Persist release reservations; provider errors propagate, interrupted cleanup stays explicit.
- Cover real Git worktrees, file operations, command isolation declarations, retry budgets, immutable patches,
  SQLite reopen, scoped cleanup, concurrency and failure paths. Update TASK_RUNTIME and security documentation.
  Version unchanged; not released.

### Paired human interaction channel (local acceptance; not released)

- Export `InteractionChannel` and `InteractionRequestClosedError`. Replace shared approval/reply queues
  with one finite outbound stream and strict, request-ID-correlated `reply()`; reject late, duplicate or
  malformed replies. Remove queue listeners, result re-enqueueing, bare answers and `resolve_approval`.
- Emit `approval_request`, `question`, `request_closed` and final `run_closed`. The engine owns channel
  closure on completion, failure, cancellation and resume; parallel steps share their run's channel.
  Missing required interaction resources explicitly deny approval.
- Add authoritative `TaskRunIdentity.root_task_id` for roots, descendants and root reconciliation runs.
  `TaskResources.run_options` injects `interaction_channel` per run; old queue options are rejected.
- Preserve file preview/hash checks, reconciliation evidence, capability checks and independent acceptance.
  Add concurrency, expiration, close-order and task-identity regressions. Version unchanged; not released.

### Model reconciliation of unknown writes (local acceptance; not released)

- Add collaboration `reconcile_task` with `task_reconcile` / moderate risk, strict descendant authority,
  optimistic locking, exact unknown-effect coverage and successful post-block read-call evidence. Return
  correctable proposal errors before mutations; preserve independent acceptance and host `resolve`.
- Persist full original write arguments, partial results, immutable reconciliation receipts and separate
  read-evidence journals. Reading evidence no longer increments task versions or invalidates optimistic locks.
  Custom task stores must implement the new read-journal methods; old intents without arguments are rejected.
- Route reconciliation through HITL with trusted previews and approval request IDs. Add host
  `TaskResources.run_options(TaskRunIdentity)` for explicit per-run interaction resource injection.
- Claim at most one fenced, read-only root reconciliation run per blocked transition, including recovery.
  Preserve run identities/events, cancellation and attempt budgets; a missing conclusion remains blocked.
- Add deterministic authority/approval/recovery regressions and an isolated real-model disconnect example.
  No version bump, publication, automatic replay or permissive validation.

### Documentation

- Align both READMEs and host/plugin/architecture/security guides with current A2A contracts, protected
  context, canonical artifact references, tool-only result submission, bounded correction and independent
  verification. Document file-change receipts and host compaction entry points.
- Fix declaration examples, removed collaboration events, task versus ordinary checkpoint settlement,
  and obsolete repository/setup references. Distinguish dated validation records from current release gates;
  remove claims of CI workflows and task policies not present in this checkout. No version bump or release.

### A2A result submission and correction (local acceptance; not released)

- Replace terminal text / `metadata.task_result` parsing with the attempt-bound `submit_task_result` tool.
  Generate its candidate schema from the contract; return strict validation errors to the model within
  a durable `policy.max_result_submissions` budget (default 3). Successful submission ends execution;
  independent host verification remains mandatory. No permissive parsing or compatibility result channel.
- Require verifier `description` and `rule_schema` at registration. Advertise registered IDs and per-verifier
  rules in delegation schemas; reject unknown IDs and invalid rules before any task/write intent is created.
- Add `replace_failed_task` and immutable `BranchReplacement` evidence for failed/cancelled direct children
  replaced by accepted children covering the same requirement revisions. Preserve failed histories;
  unresolved branches, unknown writes and blocked reconciliation still prevent acceptance.
- Migrate task fixtures/examples and the local WebUI host to the new interfaces. The package version is unchanged.

### Breaking A2A replacement

- Replace the ephemeral dispatcher and string delegation with explicitly injected TaskResources,
  immutable requirement revisions, strict contracts, durable attempts, leases and independent acceptance.
- Replace agent_call/swarm_dispatch and sidecar task state with delegate_task/delegate_tasks,
  contract-backed POR/session turns and OrchestrationPlan integration checks. No compatibility adapter.
- Add SQLite and memory task stores, immutable file artifacts, isolated Git worktrees, patch integration,
  write-intent recording, cancellation reconciliation, scoped task access and cursor-based task events.
- See docs/TASK_RUNTIME.md and A2A_TASK_RUNTIME_DESIGN.md for interfaces, validation and current limits.
- Fence ancestor authority and transitive requirement revisions; restrict output artifacts to inherited inputs
  and accepted task results. Preserve reconciliation requirements across cancellation and requirement changes.
- Reject ordinary resume/fork of task checkpoints; isolate verifier context and settle cancelled claim commits.
  Fix shutdown/activation races, cancellation capacity waits and unexpected executor failure recording.
- Record tool write intent only after argument validation and propagate typed task failures without text retries.
  Remove the ineffective Engine.close(timeout=...) parameter; Engine.close() is the shutdown entry point.

### Added

- Public `FileChange` receipts for file write/append/edit, configurable UTF-8 diff limits,
  read-only HITL previews and approval-time hash/argument checks. Expose `produces_file_changes` declarations.
- Host-only `get_compaction_state` and `compact_session`, `CompactionState`, plugin `host_operations`,
  and automatic/manual compaction events through run streams and `Engine.events`.
- Rolling summaries cover each configured batch of new rounds. Summary failures emit an explicit event
  and propagate; remove summary circuit-breaker fallback and reject obsolete boundary/config fields.
  Local integration pending; no version bump or release for these additions.

- Class-level tool and capability declarations for every builtin plugin, including
  configuration-gated tools, Chinese display names, and capability risk levels.
- `PluginRegistry.get_plugin_declaration()` for resource-free metadata discovery,
  and `get_plugin_dependencies()` for transitive prerequisites in loader order.
  Dependency validation and sorting reuse the runtime loader implementation.
- Explicit `dynamic_tools=True` on MCP: server/configuration-derived tools and
  capabilities must be inspected at runtime, not inferred from an empty static list.

### Fixed

- Require `protocol_version` in every ArtifactRef, including publication, candidate and dependency references.
  Bind the reserved local `#/$defs/ArtifactRef` output schema to the canonical definition before contract
  hashing/submission; reject overrides and unresolved/external references without relaxing validation.
- Validate complete typed collaboration/swarm arguments and required host resources before durable write intent.
  Single delegation also preflights ancestry, limits, dependencies and idempotency without creating tasks.
  Rejected nested fields,
  empty checks and malformed references no longer leave phantom unsettled writes. Preserve unknown-effect
  reconciliation and include tool names, effect IDs and settlement states in submission errors.
- Preserve persisted child failures as explicit `wait_task` observations when waiting starts execution.
  Direct host execution still raises the original failure; unexpected runtime/storage failures still propagate.
  A failed child remains failed/blocked and requires the same independent acceptance/reconciliation.
  Local acceptance only; no version bump or release.

### Changed

- Require keyword-only `ToolDeclaration.description` for model-facing tool documentation; reject
  missing or empty descriptions before plugin execution. All fixed builtin tools now take their
  model descriptions from declarations, independently of human-facing display names.
- Expand all six collaboration tool descriptions with usage, authority, restrictions and return semantics.
  Use English A2A protocol/schema descriptions and shared task/persistent-result prefix constants.
  Preserve user requirements, objectives, constraints, host agent descriptions and result/artifact content.
  Old Chinese prefixes are replaced without a compatibility path. This breaks old declaration constructors
  and prefix-based consumers; migrate both before local acceptance. `prompt_hash` changes only the
  ContextManifest audit record, not the contract digest. No version bump or release.

- `ToolDefinition.display_name` must be a non-empty string at registration,
  including late registration; `@tool` accepts keyword-only `display_name`.
- Plugin class registration and schema queries no longer construct plugins.
  Callable factories must provide `plugin_cls=` for static metadata; schemas and
  declarations belong on the class. Third-party plugin examples are updated.
- Capability risk metadata does not grant permissions or change existing tool risk
  classification. Authorization policy and UI remain the host's responsibility.

Local integration build only; no package-index release or Git tag.

## 3.3.2

### Fixed

- Settle write tools whenever they return a `ToolOutput`, including
  `ToolOutput.error`, so a known failure no longer blocks later resume or fork.
  Exceptions, timeouts, cancellation, and interrupted writes without a returned
  outcome still require reconciliation.
- Document that write tools must return failure results for rejected arguments
  or missing targets detected before writing, rather than raising exceptions.

## 3.3.1

### Changed

- Completion notices now count every delivered notice as one wakeup, including
  `inject` into a running caller. A running caller at `max_wakeups` returns
  `hold` instead of `inject`; the host writes the notice but does not deliver it
  or start a turn.
- Raise long-task defaults and bounds: `runtime.max_rounds` 500 / 1–100000,
  `sessions.max_wakeups` 100 / 0–100000, `sessions.max_active` 16 / 1–256,
  and `sessions.max_depth` 3 / 1–20.

## 3.3.0

### Added

- `Agent.fork_run` writes the selected cut's messages into the new session
  history, including system, `tool_calls`, and `tool` messages.
- `Agent.rewind_session` and `Agent.can_rewind` restore a session to the history
  loaded before a run; start checkpoints retain that history across restarts.
  Add the `on_session_rewind` plugin hook.
- Add `plugins.builtin.sessions.notices` with `notice_id`, `format_notice`,
  `decide`, `NOTICE_STATUSES`, and `CALLER_STATES`.
- Add `max_wakeups` to the sessions plugin and `turn_origin` to `SessionCaller`.
- Add `SessionInfo.scope` and show it in the session list text.

### Changed

- Session tools now reject any ancestor target for read, watch, send, and stop
  before authorization, and remove self/ancestors from `session_list`.
- Fork and resume distinguish a missing checkpoint owner from an owner mismatch.
  Checkpoints without an owner record require an identity-less caller; no owner
  migration is provided. Branch resume reports a missing owner record separately
  from a different owner.
- Harden fork rollback on cancellation and session-write failure, validate
  assistant `tool_calls` and tool `tool_call_id` structure before history restore, and propagate
  `ConfigValueError` from plugin configuration through Agent loading. Failed
  cleanup exposes `ForkFailure` and `Agent.discard_fork` for idempotent recovery.
- Require explicit `turn_origin` values to be `user` or `notice`; only an absent
  field defaults to `user`.

## 3.2.0

### Added

- Add the `sessions` plugin: `session_list`, `session_read`, `session_send`,
  `session_stop`, `session_create`, `session_watch`, and `session_wait` over a
  host-mounted `sessions.service`.
- Add `session_read` and `session_operate` capabilities.
- Add `docs/SESSIONS.md` with the host service contract, provenance, completion
  notices, and authorization rules.

## 3.1.0rc1

- Add opt-in ripgrep workspace search and content-version checks for file changes. Exact edits preserve unmatched bytes.
- Reclaim local foreground commands on timeout or cancellation. Large command output can be paged through file-backed artifacts.

- Fork a retained strategy checkpoint into an independent run and session. POR exposes a cut after every parallel result has been merged.

- Isolate compression and recall by agent and session. Anonymous runs use their own state.
- Add ordered active-run input, durable receipts, live POR progress and revision of pending steps.
- Reserve run IDs before reading checkpoints and reject stale queued resumes. A resume instruction joins the original conversation.
- Persist write-tool intent after argument validation and before dispatch. Recovery reports unresolved call IDs for host reconciliation.
- Delegate MCP transports to the optional official SDK. Remove the obsolete knowledge extra and choose Burr explicitly.
- Keep repetition and reflection state local to a run, and load scoped memory before constructing model context. Resetting a session clears its compression boundary.
- Honor the requested API listen address and resolve templates through the configured agent directory. HTTP clients receive the final POR text, token counts and cancellation outcome.
- Reject malformed model plans before replacing pending steps. The in-memory message bus releases idle listeners and pending requests on shutdown.
- Hosts can register ReAct, POR, or custom execution strategies and select them per agent.
- Examples select the bundled POR plugin in auto mode. A host-defined single-turn loop demonstrates switching implementations in YAML.
- Strategy checkpoints record the plugin name and state version. Plugins can migrate older snapshots before the loop starts.
- Plugin binding validates dependencies before initialization and rolls back partial failures in reverse order.
- Added a public strategy runtime, black-box conformance checks and `axc inspect` for resolved drivers, tools and capability policies.
- Fixed semaphore release on queue timeout and stream cleanup on early disconnect. Memory and Burr now use the same workflow lifecycle.

## [3.0.0] - 2026-10-26

### Fixed

- Isolated session history by an internal per-agent scope so identical session
  IDs cannot leak messages between agents.
- Kept an agent's persistence scope stable when its public `name` is changed at
  runtime.
- Scoped session reset and removal operations to the owning agent.

### Changed

- `SessionManager` now requires an identity seed when constructed.
- `MessagePersistence.save`, `load`, and `delete` now receive `scope_id` before
  `session_id`.
- `MessagePersistence` now includes `clear(scope_id)`.
- `Engine` now creates one session manager per agent instead of sharing a
  manager across all agents.

### Compatibility

- This release intentionally changes the `MessagePersistence` protocol and
  does not read data written with the unscoped 2.x persistence contract.

[3.0.0]: https://github.com/axclogo/AxcAgentEngine/releases/tag/v3.0.0
