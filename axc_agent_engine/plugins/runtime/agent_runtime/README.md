# Agent runtime

This plugin implements `Host`, Agent execution, request driving, behavior-plugin loading, and run lifecycle management. These implementations live in this directory; the kernel contains no Agent behavior.

It publishes `AGENT_HOST_FACTORY`, `AGENT_FACTORY`, and `EXECUTOR_FACTORY`. Model calls, sessions, message storage, tools, and workflows are declared service dependencies. Public DTOs and operation protocols live in `extensions/`.

Use an explicit bundle for the official composition:

```python
from axc_agent_engine.host import create_host

host = create_host()
# Register behavior plugins and supply model objects before creating Agents.
# Later: await host.close()
```

For custom composition, mount the selected runtime providers in a parent `Kernel`, enter `bundles.default.runtime_scope(parent)`, and request `AGENT_HOST_FACTORY` from the child with `kernel=child`. Successful exit transfers the child lifetime to Host; failed assembly retains it in `RuntimeInitializationError` for awaited cleanup and retry. The parent remains caller-owned. `HostServices` contains neither kernel selection nor workflow factories; select workflows through the `WORKFLOW_FACTORY` provider. `Host` requires a dedicated kernel and owns its lifetime. `Agent` requires an explicitly assembled resource scope. Neither implementation selects a bundle or supplies missing providers.

Each behavior plugin receives its own declared service scope. Shutdown stops runs, closes behavior plugins, then releases tool registrations. Failed cleanup remains owned for a later retry. A standalone Agent created by `create_agent()` also closes the runtime allocated by that bundle.

Host resources such as persistence, external model clients, and credentials remain host-owned. Agent YAML declares behavior configuration only.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The `runtime` entrypoint publishes Agent construction services. Each host mounts the `host` entrypoint in its own scope, publishing `runtime.agent_lookup` and declaring the factory services it consumes. Both entrypoints read this package manifest.

`host.load_agent_template(path)` raises `NotFoundError` with the path when the YAML file does not exist. Invalid YAML syntax or configuration still raises `ConfigError` or `SchemaError`; loading does not silently replace invalid configuration.

An input provider is authoritative for the messages sent to the model. Returning no messages raises `InvalidArgumentError`; the Agent never restores the original input after preprocessing. Session history is published to the cache only after its persistence write succeeds, so a failed commit leaves the prior history intact.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.

`Host.validate_agent_config(dict)` returns structured `AgentConfigIssue` values without loading Agents, invoking factories or reading referenced files. It shares configuration schemas, dependency and strategy-selection rules with loading; resource and initialize-time checks remain in instantiate. `Host.is_run_active(run_id)` is a read-only, process-local query covering admission through cleanup, including queued runs. Follow-up rejection uses `MessageDeliveryError.code` (closed, full, ownership_mismatch, message_id_conflict). Plugin declarations expose category, required_services from the manifest, required_resources and optional_resources; introspection never constructs plugins.
