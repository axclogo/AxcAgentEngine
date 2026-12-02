"""Workflow runtime factory. 创建工作流运行时的工厂函数。"""

from __future__ import annotations

from axc_agent_engine.extensions.workflow import WorkflowRuntime
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime


def create_workflow_runtime(prefer_burr: bool = False) -> WorkflowRuntime:
	"""Select the explicitly requested workflow. 按宿主声明选择工作流。"""
	if prefer_burr:
		from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime

		return BurrWorkflowRuntime()
	return MemoryWorkflowRuntime()
