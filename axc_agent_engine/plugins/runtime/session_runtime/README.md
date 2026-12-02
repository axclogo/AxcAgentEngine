# Session management

Provides `SESSION_FACTORY` for isolated Agent sessions. Optional persistence is supplied by the host; the provider does not create external storage.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.session_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Host owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

Host persistence is absent only when it is `None`; an empty store with a length is still used. Replacing or deleting history writes persistence before updating the cache. A failed persistence operation preserves readable cached history.

Session history retains input `system`/`developer` instructions but excludes the template's system prompt. The Agent inserts the current template prompt before each new run, so reloading a changed template affects the next run without retaining an obsolete template prompt in conversation history.

Execution checkpoints retain their complete model context and the required `system_prompt` source field. Resuming or forking preserves that execution's prompt; saving its session history removes only that recorded template prompt. Rewind restores the already separated session history. Checkpoints without this source field must be migrated explicitly; the runtime does not guess which system message belonged to the template.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.
