# Plugin kernel

[中文](README.zh-CN.md)

This directory is the generic plugin foundation, not a concrete Agent plugin. It knows no models,
tasks, sessions, tools, YAML, or host credentials. Product capabilities are mounted by composition code.

## Public contracts

- `ServiceKey[T](name, expected_type=None)` names a service and optionally validates its runtime type.
- `load_manifest(path, entrypoint)` and `parse_manifest(mapping_or_json, entrypoint)` validate metadata.
- `Plugin(manifest, setup, services=())` binds the selected manifest to code and typed service keys.
- `resolve_interfaces(manifest, services)` performs the same interface binding validation for registries.
- `Kernel.mount_sync(plugins)` accepts synchronous setup; `await Kernel.mount(plugins)` also accepts async setup.
- `Kernel.require(key)` and `kernel.scope.require(key)` resolve published services.
- `await Kernel.unmount(name)` refuses to remove a provider with active dependants, including child kernels.
- `await Kernel.close()` first stops plugin background work, then closes descendants, plugins in reverse
  dependency order, and root effects.

Setup receives a `Scope`. It may publish only declared services and request only declared dependencies
or its own services. Setup must return `None`. Missing services, cycles, duplicate providers and incompatible
runtime types fail rather than selecting a fallback. Independent plugins retain composition order.

Each package has one `manifest.json`. Multiple entrypoints may share the package metadata while declaring
different runtime and behavior contracts. Chinese and English names and descriptions are required; the kernel supplies no defaults.

```json
{
  "schema_version": 1,
  "id": "example_label",
  "name": "示例标签",
  "name_en": "Example label",
  "description": "向示例应用提供标签服务。",
  "description_en": "Publishes the label used by the example application.",
  "version": "1.0.0",
  "entrypoints": {
    "runtime": {
      "id": "example_label.runtime",
      "dependencies": [],
      "provides": ["example.label"],
      "requires": []
    }
  }
}
```

```python
from axc_agent_engine.kernel import Kernel, Plugin, ServiceKey, load_manifest

label = ServiceKey[str]("example.label", str)
manifest = load_manifest("manifest.json", "runtime")
kernel = Kernel()
kernel.mount_sync(
	[
		Plugin(manifest, lambda scope: scope.provide(label, "ready"), services=(label,)),
	]
)
assert kernel.require(label) == "ready"
await kernel.close()
```

`PluginManifest.package_id` identifies the package; `id` identifies the selected entrypoint; `name`,
`name_en`, `description`, `description_en`, `version`, `schema_version`, and `entrypoint` preserve its metadata. `dependencies`,
`provides`, and `requires` are immutable ID tuples. Kernel activation and unloading use the entrypoint ID.
Hard `dependencies` refer to plugin IDs in the same kernel. Prefer interface `requires` when implementations
should be replaceable; these resolve through the scope and may come from a parent. The `services` tuple binds
exactly the union of provided and required interface IDs to their Python `ServiceKey` contracts. The manifest
alone decides their direction, and missing, additional or duplicate bindings fail.

Schema version is exactly integer `1`; plugin version is three nonnegative integers such as `1.2.3`, without
leading zeroes or prerelease suffixes. There is no interface-version negotiation: interfaces match by ID and
typed `ServiceKey` contract, and an incompatible interface should receive a new ID. Unknown fields, duplicate
JSON keys, invalid or repeated IDs, ambiguous entrypoints and self-dependencies are rejected. Parsing never
imports modules or executes a manifest path. Registries and the kernel share this parser and binding resolver.

## Ownership and events

`kernel.child()` creates a child kernel; `scope.child()` creates a resource scope. Children see parent
services and may shadow them locally. Parent and sibling lookups do not see child services. Child closure
never removes a parent's registrations. A child that resolves a parent service pins its provider until the
child closes; plugin child scopes retain their parent's declared dependency boundary. Register cleanup with
`scope.defer(cleanup)` immediately after acquisition; a cleanup may be synchronous or asynchronous and should
be safe to retry after failure.
`Scope(parent)` has the same parent ownership and dependency boundary as `parent.child()`.
Successful child closure removes its parent ownership records; failed closure keeps them for retry.

Use `scope.before_close(callback)` to stop producers and workers before consumer scopes are closed.
The kernel first awaits these callbacks in reverse plugin order while keeping services available, then
closes consumers and disposes providers. `await scope.quiesce()` runs this first phase explicitly. Failed
callbacks remain retryable and prevent later disposal. A scope's ordinary `close()` also quiesces first.
Quiescing closes admission: the scope rejects new children, registrations and event dispatch, while
`require` remains available to cleanup until disposal succeeds. `scope.quiesce()` affects that scope;
`kernel.close()` coordinates the whole kernel's shutdown sequence.
Long-lived consumers must use a child scope to track borrowed providers. Looking up a local service through
the kernel's root scope is host access and does not by itself prevent unloading that local provider.

```python
def setup(scope):
	scope.before_close(worker.stop)  # Stop producing work before consumers close.
	scope.defer(worker.dispose)  # Release owned resources after consumers close.
```

The `worker` above is owned by the plugin. Stopping must retain any resources needed by consumers during
their cleanup; registering an external host resource does not transfer ownership.

`scope.on(name, handler)` registers an owned listener. `emit` awaits listeners serially; `parallel` runs
them in a task group, cancelling and awaiting siblings on failure; `transform` passes each returned value
to the next listener. All errors propagate. These methods are distinct event contracts, not automatic
fallback modes. Parent listeners are inherited by child dispatch; child listeners do not receive parent dispatch.

## Failure and cancellation

Async activation is transactional for the batch: a setup or publication failure withdraws the batch's
services and awaits reverse cleanup. Existing plugins are retained. Cleanup failures preserve failed effects
for `close()` retry and report both the activation and cleanup errors. During rollback, cleanup can still
resolve services that its scope published or previously borrowed; withdrawn services stay hidden from new consumers.
Failed cleanup retains those borrowed providers until recovery succeeds, so they cannot be unloaded prematurely.
Cancelling `mount()` also rolls back the batch, even if setup suppresses cancellation and returns.
If setup cancellation cleanup raises, that original failure propagates; rollback failure reports both errors
and retains cleanup ownership for a later `close()` retry.

Synchronous setup cannot await asynchronous cleanup. A failed `mount_sync` immediately withdraws all services
from that batch and retains its cleanup scopes. The owner must await `close()`; further mounting is rejected
until cleanup is addressed. Never drive an event loop inside a constructor. Prefer async activation when
setup owns asynchronous resources.

The host composition layer wraps synchronous Host initialization failures in
`axc_agent_engine.bundles.errors.RuntimeInitializationError`. That exception retains the original failure
in `original` and the failed kernel in `kernel`; the host must `await error.close()` and may retry it after
cleanup failure. This is a composition contract outside the kernel. Direct `mount_sync` calls preserve the
original exception, and the caller retains the kernel it created.
Cancellation and other process-control exceptions retain their original type; composition attaches the
cleanup handle as `error.runtime_initialization`, so the host can await its `close()` before propagating.

Closing is shielded from caller cancellation and concurrent close calls share disposal. Failed cleanup
is retained rather than silently discarded. A failed unmount retains the service for cleanup/retry, but
does not allow new consumers to activate against its closing provider.
Cleanup that awaits its own scope or kernel closure fails explicitly instead of deadlocking; its failed
effect remains available for a corrected retry.

## Validation

Run `.venv/bin/python -m pytest tests/kernel -q --no-cov`. Tests cover graph validation, type and publication
contracts, scope isolation, listener ownership, rollback, cancellation and cleanup retry.
