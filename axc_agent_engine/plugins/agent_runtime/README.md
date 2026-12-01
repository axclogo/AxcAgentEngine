# Agent runtime

This plugin implements `AgentHost`, Agent execution, request driving, behavior-plugin loading, and run lifecycle management. These implementations live in this directory; the kernel contains no Agent behavior.

It publishes `AGENT_HOST_FACTORY`, `AGENT_FACTORY`, and `EXECUTOR_FACTORY`. Model calls, sessions, message storage, tools, and workflows are declared service dependencies. Public DTOs and operation protocols live in `extensions/`.

Use an explicit bundle for the official composition:

```python
from axc_agent_engine.bundles.default import create_agent_host

host = create_agent_host()
# Register behavior plugins and supply model objects before creating Agents.
# Later: await host.close()
```

For custom composition, mount the selected runtime providers in a `Kernel` and request `AGENT_HOST_FACTORY`. `AgentHost` requires a dedicated kernel and owns its lifetime. `Agent` requires an explicitly assembled resource scope. Neither implementation selects a bundle or supplies missing providers.

Each behavior plugin receives its own declared service scope. Shutdown stops runs, closes behavior plugins, then releases tool registrations. Failed cleanup remains owned for a later retry. A standalone Agent created by `create_agent()` also closes the runtime allocated by that bundle.

Host resources such as persistence, external model clients, and credentials remain host-owned. Agent YAML declares behavior configuration only.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The `runtime` entrypoint publishes Agent construction services. Each host mounts the `host` entrypoint in its own scope, publishing `runtime.agent_lookup` and declaring the factory services it consumes. Both entrypoints read this package manifest.
