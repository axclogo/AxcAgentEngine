# Task runtime

[中文](README.zh-CN.md) · [Documentation](../../../docs/README.md) · [Project rules](../../../AGENTS.md)

Optional durable task service for Agent collaboration. It owns requirement revisions, task contracts,
leases, candidate results, independent acceptance, cancellation, effect reconciliation and workspace settlement.
Ordinary conversations do not require it; it does not implement an external A2A network service.

## Host integration

```python
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.plugins.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.task_runtime.contracts import TASKS

engine = create_agent_host(runtime_plugins=(task_runtime_plugin(resources),))
tasks = engine.capabilities.require(TASKS)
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

## Interfaces and registration

Implementation lives in `domain/`. Public contracts are in `contracts.py`, `models.py`, `ports.py`, `resources.py`,
`proposals.py` and `verification.py`; importing them does not load the domain runtime. `TASKS` binds `TaskRuntimePort`,
while delegation consumers use `DelegationPort` without accessing bindings, stores or verifier internals.
Task authority uses generic execution hooks; model and tool runtimes do not import task implementations.

[manifest.json](manifest.json) declares the `runtime` entrypoint, providing `tasks.runtime` and requiring
`runtime.agent_lookup`, `runtime.react_loop_factory` and `runtime.tool_policy`. The host supplies compatible providers;
the manifest neither installs dependencies nor chooses concrete implementations or host resources.

See the [task runtime guide](../../../docs/TASK_RUNTIME.md) for states, revision propagation, reconciliation,
verifier evidence, transaction boundaries and workspace release.
