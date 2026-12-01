# Model invocation

Provides `MODEL_CALLER_FACTORY`, implementing model invocation, explicit retry/fallback policy, and lifecycle hooks. Model instances and credentials remain host-owned.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.model_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Engine owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Stream completion and failure

Only complete model responses proceed to tool execution. Idle timeout or aggregation limits fail and close the stream; partial text or tool arguments never become a successful result. Once content, thinking or tool arguments arrive, automatic retries cannot splice in another response. The OpenAI adapter requires an end frame or explicit finish reason when the connection ends; EOF alone is not completion. A custom host Provider retains its own normal iterator-completion contract.

Provider error frames, token-limit termination (`length`) and content filtering (`content_filter`) fail explicitly before any requested tool runs, for both buffered and streamed OpenAI responses.
