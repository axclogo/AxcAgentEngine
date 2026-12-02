"""Execute real workspace commands through the frozen facade. 经冻结门面执行真实工作区命令。"""

import sys

import pytest

from axc_agent_engine.host import CommandExecutor, CommandSpec, WorkspaceCommandExecutor


async def test_workspace_command_public_flow_creates_cwd_and_records_failure(tmp_path):
	executor = WorkspaceCommandExecutor(str(tmp_path))
	assert isinstance(executor, CommandExecutor)
	cwd = tmp_path / "new"
	result = await executor.run(CommandSpec(argv=[sys.executable, "-c", "print('failed'); exit(7)"], cwd=str(cwd)))
	assert result.exit_code == 7
	assert cwd.is_dir()
	(log,) = (tmp_path / ".axc/logs").glob("*.log")
	assert "exit_code: 7" in log.read_text()
	assert "failed" in log.read_text()


async def test_workspace_symlink_cannot_change_command_cwd_to_outside(tmp_path):
	workspace = tmp_path / "work"
	workspace.mkdir()
	(workspace / "link").symlink_to(tmp_path, target_is_directory=True)
	executor = WorkspaceCommandExecutor(str(workspace))
	with pytest.raises(ValueError, match="outside workspace"):
		await executor.run(CommandSpec(argv=[sys.executable, "-c", "exit(1)"], cwd=str(workspace / "link")))
	assert not (workspace / ".axc").exists()


async def test_workspace_executor_propagates_log_io_failure_after_command(tmp_path):
	(tmp_path / "logs").write_text("not a directory")
	executor = WorkspaceCommandExecutor(str(tmp_path), log_dir="logs")
	with pytest.raises(FileExistsError):
		await executor.run(CommandSpec(argv=[sys.executable, "-c", "open('effect', 'w').write('done')"]))
	assert (tmp_path / "effect").read_text() == "done"


def test_workspace_executor_requires_a_workspace():
	with pytest.raises(ValueError, match="workspace"):
		WorkspaceCommandExecutor("")


async def test_filesystem_root_workspace_accepts_descendant_cwd(tmp_path):
	executor = WorkspaceCommandExecutor(tmp_path.anchor, log_dir=str(tmp_path / "logs"))
	result = await executor.run(CommandSpec(argv=[sys.executable, "-c", "print('root-workspace')"], cwd=str(tmp_path)))
	assert result.exit_code == 0
	assert result.stdout.strip() == "root-workspace"
	assert len(list((tmp_path / "logs").glob("*.log"))) == 1
