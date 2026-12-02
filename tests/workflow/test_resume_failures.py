"""Workflow checkpoint failure and recovery contracts. 工作流检查点读取失败与恢复契约。"""

import pytest

from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime
from tests.workflow.burr_telemetry_probe import verify_resume_recovery


@pytest.mark.parametrize("backend", ["memory", "burr"])
@pytest.mark.parametrize("failure", ["missing", "io"])
@pytest.mark.parametrize("recovery", ["run", "resume"])
async def test_checkpoint_failure_preserves_original_error_and_can_recover(backend, failure, recovery):
	if backend == "burr":
		pytest.importorskip("burr")
	runtime = BurrWorkflowRuntime() if backend == "burr" else MemoryWorkflowRuntime()
	error = OSError("checkpoint backend unavailable") if failure == "io" else None
	await verify_resume_recovery(runtime, error, recovery)
