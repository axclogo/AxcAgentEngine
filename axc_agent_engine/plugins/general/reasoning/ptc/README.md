# Programmatic Tool Calling

[manifest.json](manifest.json) · [plugin.py](plugin.py)

Compose registered tools inside Python via `run_code`: loops, conditions, batches and selected outputs. Focus on batch queries, multi-tool workflows and media quality aggregation. Unlike CodeAct, ordinary tools are exposed through the program SDK; terminal tools such as task submission remain directly callable.

Requires `runtime.program_loop_factory`, supplied by the official `program_runtime` composition. Users do not select the internal service. Configuration: `program_timeout=60` seconds, `max_output_bytes=65536`, `max_tool_calls=100`, all positive integers. The last limit bounds child calls per program; runtime round limits still apply.

Mount a host-owned `ProgramExecutor` through `mounts={"program.executor": executor}`. Import the protocol and DTOs from the host facade; YAML cannot contain runtime objects. Program tools require the `python_exec` capability. Missing/wrong resources and infrastructure failures fail explicitly. Plugins never close the injected executor.

The optional `LocalPythonProgramExecutor` runs local processes without filesystem, network or credential isolation. Production hosts must provide execution isolation appropriate to their permissions. Python variables do not persist between programs. Preserve cross-round data through workspace files or tool artifacts; checkpoints do not serialize interpreters.

Generated-code nonzero exits become explicit tool feedback for model correction. Configuration, bridge and provider exceptions propagate. Programs and child calls are never implicitly replayed. Cancellation/timeout joins child calls and kills local process groups; confirmed external writes cannot be undone. Resume continues from completed rounds; unresolved writes block resume under the existing rules.

The synchronous SDK supports `tools.call(name, **arguments)` and `tools.batch([{"name": name, "arguments": args}, ...])`. Results contain `success/content/error/artifacts`; check success. Batches preserve request order, bound adjacent read concurrency and serialize writes. The SDK freezes registered non-deferred, nonterminal tools for the round, excluding run_code. Listing is not authorization: every child call traverses validation, policy, approval, hooks, audit and effect settlement. Required receipts are retained even when not printed. Ordinary intermediate values stay out of model history; printed outputs and mandatory receipts enter context. Explicitly load required tools; deferred tools are not exposed in this SDK.

```yaml
name: example
runtime:
  strategy: ptc
```

For program modes, also mount an executor and grant capabilities. See [SDK](../../../../../docs/SDK.md#五种循环模式).

[Acceptance tests / 验收测试](../../../../../tests/acceptance/test_execution_modes.py)

Tasks require WorkspaceHandle.program_executor; GitWorktreeProvider accepts program_executor_factory. The global Agent mount never replaces a missing task workspace executor.

PTC rejects deferred native tools before calling the model. Explicitly load required tools so discovery hooks cannot add native actions outside the program interface. The run-scoped name `run_code` is reserved; collisions with host tools fail.

Static discovery through PluginRegistry.get_plugin_declaration exposes category="strategy", required_resources=("program.executor",), and the manifest-owned required_services. This query never constructs an executor.
