# Program runtime

Shared implementation service for CodeAct and PTC, not an additional user-selectable mode. The [manifest.json](manifest.json) runtime entry requires `runtime.tool_executor` and publishes `runtime.program_loop_factory` (public contract in `extensions.programs`). The default bundle mounts it explicitly. Custom kernels must mount this provider or a compatible service.

Each run owns a registry overlay and program state, released on loop closure. The host owns the ProgramExecutor; the service neither creates nor closes external executors. Programs use ordinary tool policy, hooks, audit and effect tracking. Coordinators do not consume a leaf tool slot; nested calls use the original shared run semaphore. Program calls are serialized, never retried automatically, and cannot recursively invoke themselves or terminal task tools.

The existing tool executor governs the whole model-requested batch, including native read concurrency, serialized writes and terminal tools. Tool result events are delivered after the batch and round-end hooks complete and the round checkpoint is saved. Pausing at a result event therefore resumes with all completed call results, without dropping or repeating other calls from that round. A cancellation during execution still follows the existing unresolved-effect rules.

No separate YAML configuration. Mode-specific configuration and host resource contracts belong to the [CodeAct](../../general/reasoning/codeact/README.md) and [PTC](../../general/reasoning/ptc/README.md) plugins. Invalid configuration, missing services, bridge failures and cleanup errors propagate. Test through [public mode acceptance](../../../../tests/acceptance/test_execution_modes.py).
