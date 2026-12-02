# Workflow execution

Provides `WORKFLOW_FACTORY` with the explicitly selected in-memory workflow implementation. Replace this service to select a different workflow backend.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.workflow_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Host owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Explicit workflow selection

`workflow_runtime_plugin(factory)` binds a `Callable[[], WorkflowRuntime]` to this package's manifest and `WORKFLOW_FACTORY` service. It does not invoke the factory during registration. Each Agent invokes the factory during instantiation. Select the provider before mounting the runtime composition; duplicate or missing providers fail instead of being silently replaced. `HostServices` does not accept a workflow factory or kernel.

Install the `workflow` extra to select Burr explicitly. Installing the extra alone leaves the official in-memory provider unchanged. Supply a host-owned checkpoint store through `HostServices(checkpoint_store=...)` when restart recovery is required; selecting a backend alone does not make checkpoints durable.

When a checkpoint store is supplied, both backends read the latest checkpoint strictly: a missing run raises `NotFoundError`, and storage failures propagate unchanged. The workflow records `FAILED` without invoking its handler; after the cause is resolved, a new run or resume can proceed.

```python
from axc_agent_engine.bundles.default import runtime_plugins, runtime_scope
from axc_agent_engine.extensions.runtime_services import AGENT_HOST_FACTORY, WORKFLOW_FACTORY
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.workflow_runtime import workflow_runtime_plugin
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.factory import create_workflow_runtime

workflow = workflow_runtime_plugin(lambda: create_workflow_runtime(prefer_burr=True))
parent = Kernel()
parent.mount_sync(
	[
		*(item for item in runtime_plugins() if WORKFLOW_FACTORY not in item.provides),
		workflow,
	]
)
with runtime_scope(parent) as child:
	host = child.require(AGENT_HOST_FACTORY)(kernel=child)
# Later: await host.close(); await parent.close(). 稍后分别关闭 Host 与父基座。
```

`runtime_scope(parent)` retains failed child assembly for `RuntimeInitializationError.close()` and never assumes ownership of the parent. Successful context exit leaves the child alive for its Host; `await host.close()` disposes that child. Closing the parent also closes its child Hosts. Factories supplied by the caller are borrowed, not automatically closed.

## Usage telemetry

`BurrWorkflowRuntime()` and `create_workflow_runtime(prefer_burr=True)` disable Burr reporting for adapter calls by default, without relying on an environment variable. To opt in, select this factory in the composition above:

```python
from functools import partial

from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime
from axc_agent_engine.plugins.runtime.workflow_runtime import workflow_runtime_plugin

workflow = workflow_runtime_plugin(partial(BurrWorkflowRuntime, telemetry_enabled=True))
```

The switch is a boolean and applies to this runtime's synchronous Burr calls. The adapter serializes these calls and restores Burr's prior process-wide setting afterward; asynchronous workflow handlers run outside that scope. It does not change environment variables or isolate unrelated host Burr calls. Burr import may still read or create `~/.burr.conf`. See the [security policy](../../../../docs/SECURITY.md#optional-burr-telemetry) for upstream version support, transmitted data, configuration-file side effects and process-wide limitations.

## Host entry point

Import ordinary host construction, resource contracts and run operations only from `axc_agent_engine.host`; no extra plugin-specific host interface is required. Runtime factories and service composition in this directory belong to plugin development, not a second ordinary host API. Access tasks through `host.tasks`, without constructing the domain runtime directly.
