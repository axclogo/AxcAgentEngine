# Workflow execution

Provides `WORKFLOW_FACTORY` with the explicitly selected in-memory workflow implementation. Replace this service to select a different workflow backend.

This is a kernel service plugin, selected by the official runtime bundle. It is not an Agent YAML behavior plugin.

```python
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.workflow_runtime.plugin import plugin

kernel = Kernel()
# Mount required providers together when the plugin declares dependencies.
kernel.mount_sync([plugin])
```

For `agent_runtime`, mount its declared providers in the same batch or use `bundles.default.runtime_plugins()`. Custom providers must publish the same service keys; missing dependencies fail immediately.

The Engine owns its child kernel scope. Closing it disposes registered plugin effects without closing a host-supplied parent kernel.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host-selected Burr backend

Install the `workflow` extra and explicitly supply a factory through `HostServices`. Installing the extra alone leaves the default in-memory backend unchanged. The factory creates the workflow runtime for each Agent; it does not make checkpoints durable by itself. Supply a host-owned checkpoint store for restart recovery.

```python
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.plugins.workflow_runtime.workflow.factory import create_workflow_runtime

engine = create_agent_host(
	services=HostServices(workflow_runtime_factory=lambda: create_workflow_runtime(prefer_burr=True)),
)
```
