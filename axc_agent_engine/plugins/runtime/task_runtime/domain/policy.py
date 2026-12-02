"""Task restrictions intersect host policy; they never grant authority. 任务约束与宿主策略取交集，不能授予权限。"""

from pathlib import Path

from axc_agent_engine.extensions.policy import PolicyDecision, PolicyRequest
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding

_FILE_WRITES = frozenset({"file_write", "file_edit", "file_append"})
_COMMANDS = frozenset({"shell", "python_exec", "pip_install"})


def task_policy(request: PolicyRequest) -> PolicyDecision:
	binding = current_binding()
	if binding is None:
		return PolicyDecision(True)
	for constraint in binding.contract.constraints:
		if constraint.kind == "forbidden_capabilities" and request.capability in constraint.values:
			return _deny(f"Task forbids capability: {request.capability}")
	if request.tool_name in {"execute_code", "run_code"} and request.capability == "python_exec":
		if binding.workspace is None or binding.workspace.program_executor is None:
			return _deny("Task programs require a host-injected isolated workspace program executor")
		return PolicyDecision(True)
	if request.capability in _COMMANDS:
		if binding.workspace is None or binding.workspace.command_executor is None:
			return _deny("Task commands require a host-injected isolated workspace executor")
		return PolicyDecision(True)
	if request.capability != "file_write":
		return PolicyDecision(True)
	if binding.workspace is None or binding.contract.workspace is None:
		return _deny("File writes require an isolated task workspace")
	if request.tool_name not in _FILE_WRITES or not isinstance(request.arguments.get("path"), str):
		return _deny("File write tool does not expose a supported path contract")
	root = Path(binding.workspace.root).resolve()
	path = (root / request.arguments["path"]).resolve()
	if not path.is_relative_to(root) or ".git" in path.relative_to(root).parts:
		return _deny("Path escapes the task workspace")
	groups = [binding.contract.workspace.allowed_paths]
	groups.extend(item.values for item in binding.contract.constraints if item.kind == "allowed_paths")
	if any(not any(path.is_relative_to((root / value).resolve()) for value in group) for group in groups):
		return _deny("Path is outside the task modification scope")
	return PolicyDecision(True)


def _deny(reason: str) -> PolicyDecision:
	return PolicyDecision(False, reason=reason, code="task.constraint_denied")
