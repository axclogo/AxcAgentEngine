# Tool registration and execution

Provides `TOOL_REGISTRY_FACTORY` and `TOOL_EXECUTOR`. Tool execution applies policy, concurrency, hooks, receipts, and write settlement. The host supplies tools and external execution resources.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.tool_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Host owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

When a parameter declares a type, `null` must be one of its permitted types; booleans do not satisfy numeric types. Nullable unions such as `type: [number, null]` follow the declared alternatives. Invalid model arguments return a correctable tool result before execution, allowing a later corrected call without performing the invalid write.

Missing tool names and invalid parameter schema declarations raise `SchemaError`. Registration checks declaration validity with JSON Schema before publishing the tool or calling the model; malformed optional or nested declarations cannot wait until a model supplies a value. This declaration check does not expand argument execution validation: it still checks the supported top-level required, type, enum, length and numeric-bound rules. More detailed value validation belongs in the tool's `validate_arguments` callback. A failed ordinary or late registration leaves the tool set, schema version and registration log unchanged, including model-name alias conflicts.

Top-level `enum` uses JSON equality: booleans differ from numbers even without a `type` declaration, while `1` and `1.0` represent the same numeric choice. Invalid enum arguments return a correctable tool result before execution.

Type checks also use JSON Schema semantics: an integral JSON number such as `1.0` satisfies `integer` without coercion, while `true` and `1.5` do not. Tool argument text rejects the non-JSON numeric constants `NaN`, `Infinity` and `-Infinity` before execution.

A configured execution or orchestration deadline fails the tool call even when cancellation cleanup returns a result. A received `ToolOutput` still confirms the write for effect tracking; a write without a returned receipt remains unresolved. Provider and hook cleanup errors propagate unchanged, including their own `TimeoutError`. Only cancellation of the run itself marks the Agent run cancelled. Parallel tool cleanup waits for all siblings and retains every failure.

Top-level property schemas may be boolean: `true` permits any JSON value and `false` rejects the property when supplied. Existing `properties` and `required` rules also apply when the root omits `type` or declares an object union. These rules do not add recursive or combination validation. Optional executable callbacks are absent only when `None`; a callable with an empty internal collection remains callable.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.

A failed `ToolOutput` keeps its original artifacts, protected records and duration. Post-tool hooks run before those records enter model or resume context; a rejected record ends the run, while the write remains marked for reconciliation. Failure messages derived from output follow the post-processed content. Nested program tool calls restore the parent invocation context after returning, including when `step_timeout: 0` disables the orchestration deadline.
