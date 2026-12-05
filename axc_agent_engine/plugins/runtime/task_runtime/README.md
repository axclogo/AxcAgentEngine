# Task runtime

[中文](README.zh-CN.md) · [Documentation](../../../../docs/README.md) · [Project rules](../../../../AGENTS.md)

Optional durable task service for Agent collaboration. It owns requirement revisions, task contracts,
leases, candidate results, independent acceptance, cancellation, effect reconciliation and workspace settlement.
Ordinary conversations do not require it; it does not implement an external A2A network service.

## Host integration

```python
from axc_agent_engine.host import create_host, task_runtime_plugin

host = create_host(runtime_plugins=(task_runtime_plugin(resources),))
tasks = host.tasks
```

The host supplies `TaskResources` with a trusted scope, stores and independent verifiers, plus a workspace provider
when needed. Resources are Python objects, not YAML values. Shutdown stops and joins task execution;
the host retains ownership of its stores. Missing required resources fail explicitly.

## Task and acceptance semantics

- Requirement revisions and submitted contracts are immutable. Children inherit applicable constraints and cannot
  expand delegated budgets or permissions. Unresolved requirements prevent execution; the host resolves them.
- A logical `task_id` survives individual attempts. Each attempt receives its own execution and session identities.
  Idempotent submission, version checks and leases prevent duplicate task creation and stale state writes.
- `ready → running → submitted → verifying → accepted` separates execution from acceptance. Agent `done` and a saved
  candidate do not establish success. All required checks and dependencies must pass for the bound requirement version.
- Accepted history remains intact after requirement changes, but old evidence cannot satisfy a new revision.
  The host submits replacement contracts explicitly. Failed batch members do not erase completed siblings.
- Waiting timeout, cancellation and external effects are distinct. Unknown effects block replay until reconciliation;
  lease fencing alone does not stop an external request. Task recovery does not resume old Agent checkpoints.
- Artifacts and evidence bind immutable content and provenance. Schema validity, hashes and requirement coverage
  do not prove semantic correctness. Business behavior and integration acceptance belong to host verifiers.

The task store commits state and events together. Artifacts and Agent checkpoints have separate storage boundaries;
failed commits may leave unreferenced artifacts. No automatic artifact GC or production distributed-storage service is supplied.

A root reconciliation deadline raises `ExecutionTimeoutError` with the task identity. A run without a
committed conclusion is recorded as `no_conclusion` with its error. A callback returning after deadline cancellation cannot report success.
Provider operation or cleanup `TimeoutError` remains the original error; it is not relabeled as this deadline.

A prepared workspace is released if registration in the task store fails. Cleanup failure retains the original
commit error in its exception chain. Cancellation during registration waits for the transaction outcome:
a committed workspace remains recorded for explicit reconciliation and release. Integration failures after
registration retain that workspace and evidence.

## Interfaces and registration

EO (Evaluator–Optimizer) supplies previously evaluated candidates, complete verification feedback and artifact
bytes to the next eligible attempt, so ReAct/POR can correct its work. It reuses `max_attempts`, `wait_task` and
independent acceptance without adding a strategy selector. Protected feedback is reference material, not permission
to resubmit old artifacts. Missing evidence or oversized context fails explicitly. See the
[EO guide](../../../../docs/TASK_RUNTIME.md#eo评估修正闭环) for usage, restart, cancellation and effect boundaries.

Implementation lives in `domain/`. Public contracts are in `contracts.py`, `models.py`, `ports.py`, `resources.py`,
`proposals.py` and `verification.py`; importing them does not load the domain runtime. `TASKS` binds `TaskRuntime`,
while delegation consumers use `DelegationPort` without accessing bindings, stores or verifier internals.
Task authority uses generic execution hooks; model and tool runtimes do not import task implementations.

[manifest.json](manifest.json) declares the `runtime` entrypoint, providing `tasks.runtime` and requiring
`runtime.agent_lookup`, `runtime.react_loop_factory` and `runtime.tool_policy`. The host supplies compatible providers;
the manifest neither installs dependencies nor chooses concrete implementations or host resources.

See the [task runtime guide](../../../../docs/TASK_RUNTIME.md) for states, revision propagation, reconciliation,
verifier evidence, transaction boundaries and workspace release.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.

Root unknown-write failures reconcile immediately regardless of exception type. execute_task rethrows the original error after reconciliation, even if the record changed. Workers continue after a durably recorded Agent attempt failure; scheduling, persistence, verification, reconciliation and cleanup failures still stop them. list_tasks(TaskQuery(...)) returns a read-only TaskPage with filtered records and an exclusive task-ID cursor. TaskResources.agent_resolver optionally supplies an async name-to-Agent resolver for submission, execution and reconciliation; it is authoritative and host-owned. See the task guide for pagination, cancellation and ownership details.

Task-mode POR owns and closes both its planning model stream and its final ReAct stream before returning. Host shutdown waits for this cleanup. Interrupted attempts retain their workspace and unknown-outcome state for explicit reconciliation; the host releases the workspace only after reconciling it.

Cancellation of an execute_task waiter only stops waiting; cancel_task persists a request, and Host.close joins execution and cleanup. Internal shutdown checks current attempt/worker/fence ownership and performs cancellation plus settlement in one transaction, while explicit integer expected_version checks remain strict. Completed and blocked outcomes are preserved, stale owners cannot cancel a newer attempt, and repeated cancellation does not interrupt cleanup again. SQLite operations join their threads before acknowledging cancellation; storage and model cleanup failures remain observable.

If monitoring cleanup fails after an Agent failure has already been settled, execution and shutdown report both errors in an exception group while retaining the original persisted outcome. A lone Agent failure keeps its original exception and worker-isolation semantics.

Persisted outcomes can precede consumer cleanup and root reconciliation. Closing during that tail still reports the original Agent failure; it does not replace the failure with cancellation. Normal runtime shutdown may cancel an owned worker without cancelling run_workers itself. Explicit cancellation of the run_workers caller still propagates, and real storage or cleanup failures remain errors.

Initialization and execution authority checks recognize committed cancellation only after validating the current owner and lease. Context and authority transactions racing with cancellation therefore stop normally, including child tasks; unrelated state, context and ownership errors remain failures. Hosts pass explicit expected_version=None to cancel the current task atomically without reading its version first; terminal or already-requested outcomes are returned unchanged. Integer versions retain strict validation, and the keyword remains required. Missing tasks still raise TaskNotFoundError. See the [task runtime guide](../../../../docs/TASK_RUNTIME.md#取消与副作用) for joining execution and cooperative shutdown limitations: the current resource protocols do not guarantee forced termination within a universal deadline.
