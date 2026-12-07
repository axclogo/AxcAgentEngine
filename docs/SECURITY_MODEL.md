# Security Model

AxcAgentEngine is not a security sandbox. Keep high-risk capabilities disabled
unless the host explicitly authorizes and isolates them. Enabling tools gives
the model access to host-defined actions.

## Capability Gates

Tools with a non-empty `capability` are denied unless the capability is listed
in Agent YAML:

```yaml
runtime:
  allowed_capabilities:
    - file_read
    - file_write
```

Hosts can also inject a custom `PolicyEvaluator`.

## Task Authority

Task authority is carried by a runtime binding, independently of model metadata. Model calls, writes and result
submission check the current attempt and its ancestor leases. Child execution and independent verification do not
inherit a parent's binding. Task checkpoint cuts cannot be resumed or forked through ordinary Agent APIs.

Task output artifacts must be produced by the current attempt or come from explicit inputs, accepted dependencies,
or accepted children of the current attempt. Sharing a scope alone does not grant access to unrelated task outputs.
Requirement revisions invalidate transitive consumers while retaining historical accepted records.

Unknown effects and rejected writes with possible external effects require reconciliation, including after cancellation or requirement changes.
Known writes confined to an attempt workspace may retry after verification rejection only when its exported patch
is bound to the candidate. Builtin file tools attest the resolved mutation path; commands require an explicit
host containment guarantee (WorkspaceHandle.contains_effects, false by default). A cwd restriction alone is insufficient.
A model may reconcile only descendants using successful, post-block read-only calls from its current attempt;
strict effect coverage and optimistic locking are rechecked after HITL approval. Host `resolve` remains separate. Descendants must be settled before their parent can be reconciled. Git worktrees isolate artifact versions;
hosts must still provide a real command sandbox and truthful tool effect declarations.

Only `submit_task_result` submits model candidates; same-attempt correction does not relax schema, authority,
version or artifact-source validation. Verifiers are host-owned code registered with explicit descriptions and
rule schemas, not model-issued approval. A valid candidate remains unaccepted until independent verification.
`replace_failed_task` preserves failed history and checks the accepted replacement's exact requirement revisions;
it cannot resolve a blocked task or an unknown effect.

Root tasks with unknown writes may claim one separate read-only reconciliation run per blocked transition.
It exposes no write/delegation/submission tools, except its own guarded `reconcile_task`; no conclusion remains blocked.
Persisted read evidence uses a separate journal and cannot invalidate task versions or be rewritten after completion.
The kernel validates evidence provenance, timing and declared effects; it cannot prove arbitrary natural-language
findings. Hosts must provide truthful read-only tools and choose the appropriate approval policy.

Model dependency and task-observation projections exclude execution credentials and internal workspace roots.
They retain status, evidence, identities and hashes. Unknown-write previews deliberately include full original tool
arguments and available results; do not place credentials in model-visible arguments. Hosts must also avoid secrets
in requirement text, artifact content or verifier details and must protect the durable evidence store. Protected context is checked after plugin hooks; compression does not grant
permission to drop evidence or treat candidate claims as authoritative state.

## Workspace Boundary

File and command tools should run with a configured `runtime.workspace`.
Workspace validation prevents basic path traversal outside that directory.
File-change approval previews do not write files; execution rejects a changed pre-approval hash or changed
arguments. This protects the preview/execution contract, not arbitrary concurrent external writers or shell
side effects. Shell changes have no `FileChange` receipt. Use process isolation for stronger guarantees.

## Command Execution

`LocalSubprocessExecutor` is a development baseline, not a strong sandbox. For
production, inject a stronger `CommandExecutor` using Docker, nsjail,
Firecracker, or a platform sandbox.

## HTTP Requests

Built-in HTTP tools reject local, private, link-local, reserved, and metadata
addresses. `webfetch` uses the same policy and revalidates every redirect target
before following it. Hosts should still add explicit network allowlists for production.

## MCP

MCP servers are external programs or remote services. Treat them as trusted
configuration. Do not allow untrusted users to configure MCP commands or URLs.

## Memory and Knowledge

Memory and knowledge plugins can persist or retrieve sensitive data. Use
tenant/user/session scoping and production-grade stores when deploying beyond a
single-user local process.

Conversation persistence is isolated by an immutable internal scope ID and the
session ID. Changing an Agent's public name after instantiation does not change
its persistence scope. Hosts remain responsible for tenant and user isolation
when sharing one persistence backend.
