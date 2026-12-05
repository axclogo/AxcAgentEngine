# Architecture

## Plugin foundation and ownership

`kernel/` is the plugin foundation: registration, declared service dependencies, scoped injection,
events, activation, rollback and cleanup. It imports only the standard library and its own modules.
Importing it does not load Agent, models, tasks, planning or concrete plugins.

The package root exports only `Kernel`, `Plugin`, `PluginManifest`, `Scope`, `ServiceKey`, the manifest parsers and the version. It does not
export or instantiate an Agent application. Public execution DTOs, protocols and service keys live in
`extensions/`; importing those contracts does not import a concrete plugin, even for type annotations.

Every actual plugin folder has a required `manifest.json`, an entry point and English/Chinese README files.
The shared parser validates package identity, display metadata, version, entrypoint IDs, plugin dependencies
and provided/required interface IDs. Runtime and behavior registration use that same parsed manifest.
Hard plugin dependencies refer to registration IDs within one Kernel; service dependencies permit interchangeable
providers. Typed `ServiceKey` bindings must match the declared interface set exactly. No manifest imports code.
Plugin versions do not negotiate interface compatibility; a breaking interface uses a new service ID.

`host.create_host()` is the explicit official composition entry point. It mounts the
selected runtime plugins and obtains the host factory through a service key. Plugin developers use
`bundles.default.runtime_scope(parent)` and `AGENT_HOST_FACTORY` for an isolated child of an explicitly assembled
parent; missing services fail without installing defaults. The `Host` and `Agent` implementations live in
`plugins/runtime/agent_runtime/` and never choose default bundles themselves.

| Directory | Responsibility |
| --- | --- |
| `kernel/` | Generic registration, service graph, scopes, events and lifecycle |
| `extensions/` | Public DTOs, protocols, typed service keys and dispatch contracts |
| `bundles/` | Explicit official compositions and optional behavior catalog |
| `plugins/runtime/agent_runtime/` | Agent host, Agent execution and per-Agent hook dispatch |
| `plugins/runtime/model_runtime/` | Model invocation, streaming aggregation and usage accounting |
| `plugins/runtime/tool_runtime/` | Tool registration, orchestration and policy execution |
| `plugins/runtime/session_runtime/` | Session and message history implementations |
| `plugins/runtime/workflow_runtime/` | Workflow execution and checkpoint restoration |
| `plugins/runtime/task_runtime/` | Public task contracts plus private task domain implementation |
| `plugins/general/reasoning/por/` | POR strategy and planning implementation |
| `plugins/<categories>/<plugin>/` | Other optional capabilities, manifest, configuration and bilingual guides |
| `plugin_support/` | Shared pure helpers without implementation selection |
| `adapters/` | Explicit host-selected model clients, stores, command executors, HTTP API and CLI |
| `sidecar/` | Host-driven orchestration, evaluation and simulation applications |

Runtime capabilities are provided by registered plugins. ReAct and risk assessment publish explicit runtime
services; behavior instances are selected separately in Agent YAML. Every behavior instance is adapted to
an independently owned Kernel plugin scope. The loader uses Kernel dependency validation and rollback;
Agent shutdown does not run a second independent cleanup algorithm.

Plugins cooperate through public ports and declared service keys. Agent/model/tool/session factories return
Protocols, so replacements need not inherit official classes. Task delegation uses its public gateway without
accessing internal stores or bindings. Human approval obtains risk classification and preview through services.
Auxiliary model calls require a bound service scope; standalone hosts use `bind_model_services(scope)` explicitly.

The kernel has no knowledge of Agent capabilities. Credentials, external clients and stores remain host-owned.
Command tools require an injected `CommandExecutor`; missing resources fail before creating environments or
running commands. Registering a service does not implicitly transfer ownership of injected host resources.

Async `Kernel.mount` awaits transactional rollback. `mount_sync` withdraws failed publications immediately
but retains deferred cleanup for an explicit awaited close. Missing providers, duplicate publication,
cycles and incompatible service types fail. `Scope.before_close` registers work stoppage before resource
release: close first quiesces plugins, then closes consumer scopes, then destroys providers in reverse order.
Failed cleanup remains retryable. Long-lived consumers resolve services through their own child scopes;
those borrows prevent provider unloading until the consumer scope closes. A root host lookup is a temporary
lookup and does not pin its own providers indefinitely. Events support serial dispatch,
parallel dispatch and value transformation through scope-owned subscriptions.

See the [kernel contract](../axc_agent_engine/kernel/README.md) and
[Chinese kernel guide](../axc_agent_engine/kernel/README.zh-CN.md).

## Categories, plugin boundaries and identity

The official tree groups foundational implementations under `plugins/runtime/` and other capabilities under
`plugins/general/` by responsibility. Categories may nest to any depth. A directory containing a plugin's
`manifest.json` is the plugin boundary; its ancestors are organizational namespaces, not plugins. They do not
need dummy manifests or plugin entrypoints, and importing a category does not load its children. Optional media, video and game
plugins live under `plugins/media/`, `plugins/video/` and `plugins/game/`; hosts explicitly compose them and own external resources.
Game composition reuses the generic app project/runtime/release and interaction testing services; Godot is an explicit
engine adapter. Media providers, browsers, platform SDKs, credentials and publishing accounts remain host-owned.

Video processing transforms files and renders outputs. Video projects own the canonical editing document and atomic
project/command persistence; `video_editing` adds Agent tools over the public editing service. UI adapters submit the
same versioned commands as Agents. The [project protocol](../axc_agent_engine/plugins/video/video_project/README.md#editor-neutral-editing-protocol)
uses RFC 6902 patches inside a versioned envelope, with shared undo/redo. It does not embed an editor, transport or OTIO
implementation. File interchange and host UI adaptation are separate from editing transactions.

Manifest package IDs, entry IDs and service IDs are independent of filesystem and Python module paths. Moving a
plugin preserves registration identity, YAML keys and declared dependencies. A `runtime` manifest entry is not inferred from the `runtime/` category: ReAct and risk_guard live under `general/` and also publish runtime services. Development tools recursively find
manifests and associate files with the nearest owning manifest instead of assuming a fixed path depth. This scan
supports checks, documentation and packaging only. Runtime code explicitly imports chosen implementations and
registers/mounts them; official bundles remain explicit compositions, not directory discovery loaders.

An actual plugin may publish a host-specific `host.py` with explicit `__all__`. That export list describes what an
application may construct or inject; it does not automatically make implementation classes cross-plugin contracts.
Plugin collaboration still requires an explicitly public protocol/service contract and declared manifest dependencies.
The ordinary `axc_agent_engine.host` facade and its behavior are unchanged by the directory move.

## Ordinary Agent Data Flow

```
create_host(services=HostServices(...), resources=..., concurrency=..., plugin_registry=..., runtime_plugins=...)
  → create the official default runtime composition
  → publish the Agent lookup service and mount explicitly supplied runtime plugins
  → receive explicit PluginRegistry (the official bundle registers five modes when omitted)
  → create ExecutionServices(artifact_store, message_bus, capabilities,
      audit_sink, checkpoint_store, command_executor, policy_evaluator)

Host.load_agent_template(yaml)
  → parse YAML → AgentConfig
  → return AgentTemplate

await template.instantiate(models=AgentModels(...), mounts=..., metadata=..., overrides=...)
  → materialize AgentConfig with overrides
  → bind Agent-level model objects
  → create PluginContext (agent-level LLM, stores, capability scope)
  → validate plugin schemas and dependency graph → initialize dependencies first
  → create Agent with an internally scoped SessionManager
  → select the strategy, register plugin tools, then freeze the tool registry
  → make the Agent available through the host Agent lookup service
  → return Agent

Agent.run/stream_run(input, *, session_id=None, options=None)
  → _execution_context(request)
      → clone Host-provided ExecutionServices into ExecutionContext
      → write agent_name/session_id metadata
  → _create_executor(ctx) binds the selected strategy and its run-scoped runtime
  → restore session context
  → Executor.run_stream(user_message)
      → initialize input and system messages for a new run
      → run start hooks and insert the collected plugin context
      → create and run the selected loop (official ReAct/POR/EO/CodeAct/PTC or host plugin)
      → official ReAct path:
          ├─ transform_messages (plugins)
          ├─ check_should_stop (plugins)
          ├─ LLMCaller.call (stream or sync)
          │   ├─ pre_llm_call hooks
          │   ├─ primary LLM (configured retry; fallback only when explicitly configured)
          │   ├─ StreamAggregator (real-time on_delta → queue)
          │   └─ post_llm_call hooks
          ├─ POR auto mode only: TransactionRouter.route(message)
          │   └─ if action=por_plan → PORRunner
          ├─ if tool_calls:
          │   └─ execute_tool_calls (orchestrator)
          │       ├─ partition (read=concurrent, write=serial)
          │       ├─ pre_tool_call hooks (errors propagate)
          │       ├─ capability policy (explicit allowed_capabilities)
          │       ├─ validate_arguments (enum/range/type)
          │       ├─ execute with timeout + retry (read-only only)
          │       └─ post_tool_call hooks (ToolOutput)
          └─ on_round_end hooks
      → on_execution_complete (modifies result before DONE)
      → on_execution_end
  → save session (auto-persist)
```

## Typed Assembly and Function Boundaries

`HostServices` exposes flat, named fields for stores, audit, policy, commands and input acquisition.
These host resources are Python runtime objects, never YAML configuration. Kernel selection and workflow
factories are not HostServices fields: custom kernel composition uses `runtime_scope(parent)` with
`AGENT_HOST_FACTORY`; workflow selection uses `workflow_runtime_plugin(factory)` publishing `WORKFLOW_FACTORY`.
The scope context delimits synchronous composition, not the lifetime of a successful Host. The Host closes
its child kernel; its parent remains caller-owned. Failed composition retains a retryable cleanup handle.
`AgentDefinition` holds identity and behavior; `AgentModels` binds providers;
`AgentResources` binds sessions, tools and execution ports, with `AgentScheduling` owning admission/workflow ports.
Only the bundle selects default implementations; the host and execution components depend on public service contracts.

`RunOptions` carries typed run control, model options and attribution into request normalization.
`RunRequest.create` still validates and snapshots dictionaries and messages per run.
`ArtifactLifetime` makes run ownership, durability and expiration consistent across text, bytes and file references.
Typed option objects replace wide signatures; no catch-all keyword adapters preserve the old interfaces.

`ExecutionServices` extends host ports with run control, the capability scope and event delivery.
These internal fields are absent from the `HostServices` constructor. Tool orchestration deadlines
are declared by each tool through `orchestration_timeout`; generic tool orchestration never selects a protocol by tool name.
Unexpected tool exceptions propagate independently of effect tracking. Recoverable business rejections
use `ToolOutput.error`; only actual engine deadline expiry becomes an execution timeout result.

ReAct separates model streaming, tool execution and authoritative result submission.
HTTP presentation owns the underlying stream and closes it when its consumer disconnects.
Simulation separates actor selection, step execution and report termination; unexpected programming defects propagate.
Tool definition factories construct fresh schemas and preserve their instance-bound handlers.

`tests/boundaries/test_function_structure.py` checks every source function, including nested functions:
no more than 50 physical lines from `def` through its last statement, and no more than five named parameters
(excluding `self` and `cls`, including keyword-only parameters). Existing concrete-plugin import guards remain enforced.

## Builtin Plugin Boundary

Official builtin plugins keep agent behavior in the plugin and external resource
ownership in the host:

- Plugin logic may choose retrieval, memory, graph, tracing, or skill strategies.
- YAML config only describes stable behavior and policy.
- Runtime objects are bound through `mounts` at `await template.instantiate(...)`.
- `overrides` only patches YAML-serializable config fields. It cannot inject
  client/store/provider objects or change official resource slots.
- Builtin plugins must not create external network clients from plugin YAML
  endpoint/API-key fields.
- Missing required resources and resource call failures are explicit errors, not
  silent fallback paths.

Knowledge selects one host-owned `knowledge.index`: default `WenSuo-BGE` uses WenSuo's
persistent BGE/fused retrieval, while `External-Embedding` uses the host's selected embedding model.
The plugin exposes typed search and optional version-bound reading. Index construction,
model clients, credentials and persistence belong to the host; configuration and mode mismatches fail.

## Ordinary Conversation POR (Plan-Observe-Replan)

The official POR plugin supports `plugins.por.mode` values `por_first` (default) and `auto`.
The official bundle registers ReAct, POR, EO, CodeAct and PTC when no custom registry is provided.
`runtime.strategy` enables the selected registered strategy; an explicit disabled flag fails.
A sole enabled strategy is selected without this field; multiple enabled strategies require it.
Custom registries must register selected implementations. Missing resources and services fail.
The engine has no default concrete loop, builtin resource-name table, or `runtime.routing` schema.
`plugins.por.mode` is owned by POR; pure ReAct uses `plugins.react.enabled: true`.

`create_plan` is an internal function in `planner.py` that constructs a Plan
dataclass from parsed JSON. It is NOT a tool in ToolRegistry.

In auto mode the router hands a detected plan to PORRunner. In por_first mode the strategy asks PlanningService for the initial plan.

- POR dispatches at most `plugins.por.max_parallel_steps` ready steps per batch (default 4). Each step receives its declared prerequisite results.
- Serial and isolated step loops charge the same run round counter. The step deadline covers model and tool waits. The executor applies the total timeout while waiting for strategy events and closes the producer on expiry.
- Observer requires a strict typed model decision; invalid JSON, coercion and contradictory success claims fail.
- Successful steps requesting replanning stay done. Failed historical steps become superseded only after a valid replacement plan is committed.
- Provider and hook failures terminate execution; they do not trigger heuristic fallback or fabricated plans.
- Replanner: topological step dependencies, max 3 replans

## Multi-Agent Collaboration

Engineering collaboration explicitly mounts the durable task runtime plugin:

```
Host requirement revision → immutable TaskContract → transactional submission
  → claim with lease / fence → build required context manifest
  → task-bound Agent run with protected context and per-run task tools
  → submit_task_result → staged immutable TaskResult + artifact references
  → independent host verifiers → accepted / failed / blocked
```

- Collaboration and swarm resolve `TASKS` through `PluginContext.capabilities`; the task plugin owns this public key. Missing task services fail. There is no dispatcher or reply-string protocol.
- `run_workers()` scans persisted ready rows. Submission does not depend on worker subscription timing.
- Task-mode POR uses `ContractPORLoop`: `por_first` plans strict delegated contracts; `auto` stays in ReAct without guessing a task graph from text. Local dialogue POR steps carry no delivery acceptance authority.
- Model candidates only enter through `submit_task_result`; bounded validation errors return to the same attempt. Terminal text is not parsed as a candidate. The task plugin privately adapts Agent execution into typed `TaskResult`; hosts use `host.tasks` and do not construct TaskExecutor.
- Verifier registrations declare descriptions and rule schemas; delegation exposes the available IDs and validates rules before writes.
- Accepted replacements for failed/cancelled direct children require immutable `BranchReplacement` evidence. Blocked/unknown-effect branches require evidence-backed model reconciliation or explicit host resolution.
- `MultiAgentSession` takes TaskRuntime and a host contract factory for each turn.
- `OrchestrationService` requires a separate integration contract covering every plan member.
- Waiting parents release execution slots; session exclusion remains held.
- Cancellation, expired leases and unresolved tool writes prevent further writes and acceptance.
- Task events are persisted with sequence cursors; raw model events are not a task ledger.
- SQLite transactions commit task state and events atomically. No network outbox is needed for the local polling worker.
- Git worktrees export immutable patches; sandbox command executors remain explicitly host-owned.

See [Task runtime](TASK_RUNTIME.md) for contracts, resources, recovery and the breaking API changes.

### Required task context

`ContextBuilder` records a `ContextManifest` for the exact encoded prompt and source versions.
Dependencies are projected into `DependencyContext`, separating authoritative status and verifier evidence
from candidate claims without exposing worker credentials or internal workspace roots. Publication and task
observations carry protected `ToolOutput.context_records`. Exact value/reference encoding removes repetition;
ordinary history summaries cannot replace these records. After plugin hooks, the active task execution extension checks their presence
and the configured estimated input budget including tool schemas. Required UTF-8 byte limits are also enforced.
`prompt_hash` audits input bytes and does not participate in the contract digest.

Task execution uses a per-run tool registry overlay for result/disposition tools; the shared Agent registry
is not mutated. The overlay still sees late plugin registrations, such as MCP tools. Custom execution strategies
used for tasks must execute the task submission tool and stop on its accepted proposal; a plain text reply loop
alone cannot deliver a task result.

### File changes and compaction operations

File write/append/edit tools return `FileChange` metadata; HITL dry-run previews check the original hash again
before execution. Compress maintains rolling summary boundaries and emits success/failure events. Hosts query
or trigger compaction through `Agent.get_compaction_state` / `compact_session`; these are not model tools.
See [plugin declarations](PLUGIN_DECLARATIONS.md) for receipt fields, budgets, event channels and concurrency errors.

## Plugin Hook Lifecycle

```
initialize(config, plugin_ctx)     # Agent-level plugin instance initialization
├─ on_execution_start(exec_ctx)    # Per-request, reset run state here
│   ├─ inject_context() → str      # Sync: inject into system prompt
│   ├─ transform_messages()        # Async: modify message list on the run event loop
│   ├─ pre_llm_call()              # Sync: modify messages/tools before LLM
│   ├─ [LLM call]
│   ├─ post_llm_call()             # Async: observe LLM response
│   ├─ pre_tool_call()             # Async: allow/reject/modify tool args
│   ├─ [tool execution]
│   ├─ post_tool_call(ToolOutput)  # Async: modify ToolOutput
│   ├─ on_round_end()              # Async: observe round completion
│   └─ should_stop()               # Sync: signal early termination
├─ on_execution_complete()         # Async: modify final result before DONE
├─ on_execution_end()              # Async: cleanup, always called
└─ close()                         # Release resources owned by this plugin instance
```

## Tool Execution Pipeline

`runtime.parallel_tool_calls: false` serializes tool execution even when a model or custom loop submits multiple calls. With parallel execution enabled, `runtime.max_parallel_tool_calls` sets a positive per-run limit (default 4), shared by POR steps. Adjacent read-only calls can overlap. Writes retain their position between read batches, and results follow request order.

All tools return ToolOutput. Non-ToolOutput returns are rejected.
Tools with a non-empty capability are rejected unless the capability is listed
in `runtime.allowed_capabilities` or a custom policy evaluator allows them.

```
orchestrator.execute_tool_calls
  → partition_tool_calls (read-only=concurrent batch, write=serial)
  → _execute_single:
      1. pre_tool_call hooks (errors propagate; explicit rejection returns false)
      2. resolve ToolDefinition from registry
      3. evaluate capability policy
      4. build ToolContext (workspace + ExecutionServices)
      5. executor.execute_tool (validate → retry → timeout → enforce ToolOutput)
      6. post_tool_call hooks (receive/return ToolOutput)
  → message_store.append_tool_results uses ToolOutput.context_view()
```

Large results stored via ArtifactStore, retrievable via artifact_read/artifact_search/artifact_page tools.
HTTP tools block localhost/private/link-local/reserved destinations before
request execution. Command tools require a host-injected `CommandExecutor`; missing executors fail explicitly.
Hosts can select `LocalSubprocessExecutor` for local development. Local output is captured on disk with at most 1 MiB per
stream returned inline. A larger stream is retained as a complete file under the command working directory’s
`.axc/logs/`; command tools register that path with the host artifact store. Retain the file for the lifetime of
its artifact reference. `CommandResult.stdout_path` and `stderr_path` identify streams stored on disk. A host executor returning these fields supplies paths its artifact store can read. POSIX commands run in a dedicated process group, reclaimed on exit, timeout or cancellation.
On Windows, timeout and cancellation request tree termination with `taskkill /T /F`. A host executor owns the
lifecycle of remote jobs and any processes that detach from its control.

## Storage Protocols

Protocol interfaces with in-memory reference implementations; these do not require an external storage server:
- KVStore: key-value with TTL
- MessagePersistence: message storage keyed by opaque scope ID and session ID
- SpanStore: tracing span persistence
- VectorStore: embedding search (linear scan, ~1000 entries)
- MessageBus: pub/sub with max_idle auto-exit
- ArtifactStore: large tool output storage with paged retrieval
- AuditSink: structured tool audit events
- CheckpointStore: durable execution checkpoints

Task resources are separate and explicitly injected: `TaskStore` (memory or SQLite),
`TaskArtifactStore` (memory or immutable files), `VerifierRegistry`, and optional `WorkspaceProvider`.
They have no implicit production resource fallback. Generic `ArtifactStore` paging/TTL is not task-artifact GC.

`MessagePersistence` receives an opaque, deterministic `scope_id` from the
engine for `save`, `load`, `delete`, and `clear`. Persistence implementations
store the scope as part of the key and do not derive it from the Agent's public
name at call time.

Host injects stores, message bus, audit sink, checkpoint store, custom policy,
and command executor services into every Agent-created ExecutionContext.

Session loading uses only the requested `(scope_id, session_id)` key; it does not fall back to unscoped records or infer their ownership.

## Resume and cleanup

A resume request goes through the workflow runtime to recover a snapshot. The executor checks the strategy name, validates its state version, and applies any migration before starting execution hooks or constructing the loop. A failed migration leaves the source checkpoint available for inspection or retry.

Memory and Burr share the transitions used for run, pause, resume and terminal events. Burr supplies its state representation and resume action. Both adapters track workflow status in process. Recovery in a fresh process requires a host checkpoint store that can read the saved snapshot. A closed, unfinished stream pauses the workflow. Agent session writes and release of concurrency slots finish before the caller receives a terminal event.

A completed execution checkpoint contains the final reply. Resuming it with no pending input returns that reply after ownership and strategy validation. The replay leaves the checkpoint and any newer session history intact. New input starts another loop from the saved conversation. An interrupted snapshot with missing tool results stops before a model request and reports the outstanding call IDs.

`Agent.rewind_session(session_id, before_run_id=...)` restores the history that was loaded when that run started. The start checkpoint records that history, so the record survives restart with a durable store. The call holds the same session reset gate as `reset_session`, calls `on_session_rewind` before rewriting history, and leaves checkpoints in place. `Agent.can_rewind` reports whether the record exists and is valid. Cuts at or after the rewound run become semantically invalid; the host stops offering them.

A checkpoint without an owner record may only be forked or resumed by a caller that supplies no `tenant_id` or `user_id`. Identity-bearing callers receive an explicit missing-owner error; a different owner receives an identity-mismatch error. The engine provides no migration for old ownerless cuts.

### Run-local control

Each executor owns one FIFO inbox, message history and checkpoint writer. Input admission, consumption, plan revision and tool-write intent share the writer lock. A running POR graph publishes plan and step progress to its consumer. Closing the stream joins the graph and its outstanding step tasks. Task attempts have separate run and checkpoint IDs. Task checkpoints carry a trusted `task_attempt` field and cannot be resumed or forked through ordinary Agent APIs; interrupted attempts require TaskRuntime reconciliation before a new attempt.

The agent shares compression configuration across runs. It keeps buffers, observations and file caches in the execution context. A named run restores and saves its session boundary through the selected store. Anonymous runs start clean.

The in-memory message bus keeps agent inbox subscriptions open while idle. Hosts can pass `idle_timeout_seconds` to set an idle timeout in seconds. Closing the bus wakes subscribers and pending request callers immediately. Each short-lived reply channel is removed when its last subscriber leaves.

## Execution forks

A host selects a retained checkpoint with `cp.forkable` from its own `CheckpointStore.list_checkpoints(run_id)`. A rejected position exposes its reason in `cp.fork_blocker`.
`await agent.fork_run(run_id, cp.id, metadata=identity)` checks the exact cut, saves a single independent checkpoint, and writes the cut's messages into the new session history. The returned `ForkedRun` contains fresh run and session IDs. The source may still be running.

Fork publication uses compensating cleanup, not a cross-store transaction. If the checkpoint write fails, no session history is written. If the session write fails (including cancellation), the engine removes the new checkpoint and the branch session. The checkpoint store and message persistence have no shared transaction; when cleanup itself fails, the original exception is re-raised with an attached `ForkFailure`. The host then calls `Agent.discard_fork(failure.branch_run_id, branch_session_id=failure.branch_session_id)` after storage recovers; that call is idempotent, removes only the branch IDs, and never touches the source run. A process crash between the two writes can leave one side. The engine cannot return a `ForkFailure` after process loss; the host must discover the orphan from its checkpoint and session stores.
Resume the child through `agent.stream_resume_run(child.run_id, message, options=RunOptions(metadata=identity))`.
The source can be deleted after creation. Every later child checkpoint records the immediate source run and cut in
`metadata["forked_from"]`. A child can be forked by the same operation.

A cut includes admitted messages, recorded tool results, the strategy cursor and portable session data.
Queued input, receipts, current cancellation, and billing belong to the originating run. An unfinished branch
inherits the round cursor. A completed branch replays its saved result without model calls and starts a fresh
round budget when given new input. Its session history is written back when the child executes.
Old or expired cuts, an incompatible strategy or plugin set, and unresolved writes fail explicitly.

宿主负责调用授权、多进程单写、检查点保留期限，以及将切点与 Git 工作区、制品或外部系统版本关联。
引擎从切点继续时不会重放历史工具调用。切点之后的工作可能由两个分支分别执行，文件和外部副作用由宿主隔离。
分叉和分支恢复时传入原始租户与用户身份；同时提供记忆插件配置的其他作用域字段。

### Evidence-bound model reconciliation

Tool dispatch persists full write intent and actual read-call observations. Read evidence lives in its own
transactional journal so reads do not change task optimistic-lock versions. The collaboration adapter validates
`reconcile_task` before HITL and revalidates atomically when committing the immutable receipt and state transition.
Root reconciliation is separately fenced and claimed once per blocked epoch; its registry contains only read-only
tools and its self-only reconciliation entry point. It cannot resume a normal attempt or submit a business result.
Host run resources enter through `TaskResources.run_options`; policy and approval remain host-controlled.
See [task runtime](TASK_RUNTIME.md#模型核对未知写入) for contracts and recovery behavior.


## Lifecycle, accounting and storage boundaries

Each Agent owns demand-driven run producers and host-operation tasks. Shutdown first rejects new work,
then cancels and joins owned work before plugin cleanup. The consumer is not the lifecycle owner.
Concurrent close callers share cleanup; cancelling a close waiter does not abandon cleanup.
Duplicate loaded Agent names are rejected. Unload before explicit replacement.
Cleanup attempts all plugins in reverse initialization order, raises grouped failures, and retains failed
resources for retry. Initialization errors and rollback errors are reported together.

StrategyRuntime exposes public `model_caller`, `tools`, `hooks`, `context`, `messages`, `stream`,
`checkpoint` and `started_at` fields. Official and third-party loops use the same interface.
Plugin names and resource requirements are validated by plugin declarations and schemas, not the engine.
`exclusive_host_operations` declares operations requiring an idle, exclusively held session.

Auxiliary model calls use typed `chat()` responses through `llm.calls.auxiliary_text`, retain the injected
provider identity, account for usage in the current run/isolated child and notify `post_llm_call` with
`kind="auxiliary"` and `purpose`. They have separate prompts and do not reapply primary conversation
transforms or tool submission rules. Invalid tool-call replies fail after usage is recorded.
Recursive model calls from auxiliary telemetry hooks fail. Terminal usage includes execution-end hooks.
The final context guard counts both messages and tool schemas after pre-call hooks; compression reserves
schema tokens before selecting optional history. Token counts are estimates, not provider tokenizers.

TaskStore separates read transactions from writes. SQLite readers use BEGIN/query_only and WAL;
writes retain BEGIN IMMEDIATE. Indexed status queries and exclusive cursors bound scheduler pages.
`host.ArtifactRef` is the eight-field immutable task evidence wire format. `host.ToolArtifactRef`
is the separate generic tool-output/storage reference. They are not interchangeable.
