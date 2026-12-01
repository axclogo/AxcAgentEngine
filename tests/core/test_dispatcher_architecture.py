"""Task execution has no ephemeral message dispatcher. 任务执行不再依赖临时消息分发器。"""

from pathlib import Path

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionServices


def test_removed_message_dispatcher_is_not_a_parallel_execution_path():
	root = Path(__file__).resolve().parents[2]
	assert not (root / "axc_agent_engine/core/dispatcher.py").exists()
	assert "dispatcher" not in ExecutionServices.__dataclass_fields__
	assert "dispatcher" not in PluginContext.__dataclass_fields__
