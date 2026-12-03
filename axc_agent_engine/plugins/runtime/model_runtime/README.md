# Model invocation

Provides `MODEL_CALLER_FACTORY`, implementing model invocation, explicit retry/fallback policy, and lifecycle hooks. Model instances and credentials remain host-owned.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.model_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Host owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Stream completion and failure

Only complete model responses proceed to tool execution. Idle timeout or aggregation limits fail and close the stream; partial text or tool arguments never become a successful result. Once content, thinking or tool arguments arrive, automatic retries cannot splice in another response. The OpenAI adapter requires an end frame or explicit finish reason when the connection ends; EOF alone is not completion. A custom host Provider retains its own normal iterator-completion contract.

Provider error frames, token-limit termination (`length`) and content filtering (`content_filter`) fail explicitly before any requested tool runs, for both buffered and streamed OpenAI responses.

The idle deadline only covers waiting for the next chunk. Once that deadline expires, a provider that handles cancellation by ending normally or yielding another chunk still produces an idle-timeout failure. A provider's own `TimeoutError`, including one raised during cancellation cleanup, propagates unchanged; it is not relabelled as an idle timeout or automatically retried. Cancellation waits for provider cleanup and preserves its failure on every supported Python version.

The enclosing run and POR step deadlines preserve the same distinction: they report their own expiration without replacing provider cleanup errors.

Plugin clients of `MODEL_CALLER_FACTORY` may pass a `StreamSink` to receive live events. An empty sink is still supplied, including one that drains immediately; only `None` selects buffered stream events in the returned result.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.

Providers receive the public ModelCallContext through the context keyword on chat/stream. Main calls use purpose="conversation"; auxiliary calls preserve their purpose (summaries, observations, memory extraction, etc.). Retries, explicit fallback and RateLimitedProvider preserve it. OpenAIClient consumes context locally and never sends it as an API parameter. The host owns purpose-based routing and accounting. Direct client calls may omit context; engine model_options cannot replace it.
