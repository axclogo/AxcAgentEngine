"""Sandbox provider factories. 创建沙箱提供器的工厂函数。"""

from __future__ import annotations

import os

from axc_agent_engine.adapters.commands._workspace import WorkspaceCommandExecutor
from axc_agent_engine.adapters.commands.code import PowerShellSandboxExecutor, PythonSandboxExecutor
from axc_agent_engine.adapters.commands.local import LocalSubprocessExecutor
from axc_agent_engine.adapters.commands.policy import DefaultCommandPolicy, PolicyCommandExecutor
from axc_agent_engine.extensions.commands import CommandExecutor, CommandPolicy


class LocalSandboxProvider:
	"""Default workspace sandbox provider with command policy enforcement. 应用命令策略的默认工作区沙箱提供器。"""

	def __init__(self, workspace: str, *, policy: CommandPolicy | None = None) -> None:
		self.workspace = os.path.realpath(workspace)
		self.policy = DefaultCommandPolicy() if policy is None else policy

	def command_executor(self) -> CommandExecutor:
		return WorkspaceCommandExecutor(
			self.workspace,
			inner=PolicyCommandExecutor(LocalSubprocessExecutor(), self.policy),
		)

	def python(self) -> PythonSandboxExecutor:
		return PythonSandboxExecutor(self.workspace, command_executor=self.command_executor())

	def powershell(self) -> PowerShellSandboxExecutor:
		return PowerShellSandboxExecutor(
			self.workspace,
			command_executor=self.command_executor(),
		)
